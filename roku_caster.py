#!/usr/bin/env python3
"""
Roku Stream Caster
A simple local web interface that extracts direct video streams using yt-dlp
and casts them to a Roku device on the local network via Roku ECP.

Only external dependency: yt-dlp (either Python package or CLI binary).
"""

from __future__ import annotations

import argparse
import html
import ipaddress
import json
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

# In-memory registry of proxied streams (stream_id -> metadata)
PROXY_STREAMS: dict[str, dict[str, Any]] = {}
PROXY_LOCK = threading.Lock()
MAX_PROXY_STREAMS = 20

ROKU_ECP_PORT = 8060
PLAY_ON_ROKU_APP_ID = "15985"
YOUTUBE_ROKU_APP_ID = "837"

# yt-dlp format selector favoring single-file H.264/AAC MP4 or HLS streams that Roku supports natively.
FORMAT_SELECTORS = {
    "auto": (
        "best[ext=mp4][vcodec^=avc1][acodec!=none]/"
        "best[ext=mp4][acodec!=none][vcodec!=none]/"
        "best[protocol^=m3u8][acodec!=none][vcodec!=none]/"
        "best[protocol^=m3u8]/"
        "best[acodec!=none][vcodec!=none]/"
        "best"
    ),
    "mp4": (
        "best[ext=mp4][vcodec^=avc1][acodec!=none]/"
        "best[ext=mp4][acodec!=none][vcodec!=none]/"
        "best[acodec!=none][vcodec!=none]/best"
    ),
    "hls": (
        "best[protocol^=m3u8][acodec!=none][vcodec!=none]/"
        "best[protocol^=m3u8]/"
        "best[acodec!=none][vcodec!=none]/best"
    ),
}

ALLOWED_ROKU_KEYS = {
    "Play",
    "Rev",
    "Fwd",
    "InstantReplay",
    "Back",
    "Home",
    "VolumeDown",
    "VolumeUp",
    "VolumeMute",
    "Up",
    "Down",
    "Left",
    "Right",
    "Select",
}


def validate_ip(ip_str: str) -> str:
    ip_str = ip_str.strip()
    try:
        ipaddress.ip_address(ip_str)
    except ValueError as exc:
        raise ValueError(f"Invalid Roku IP address: {ip_str!r}") from exc
    return ip_str


def get_local_ip_for_target(target_ip: str) -> str:
    """Determine the local LAN IP address used to reach target_ip."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((target_ip, ROKU_ECP_PORT))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def query_roku_device_info(ip: str, timeout: float = 2.0) -> dict[str, str]:
    """Fetch friendly name and model from a Roku's ECP /query/device-info endpoint."""
    info = {"ip": ip, "name": f"Roku ({ip})", "model": ""}
    url = f"http://{ip}:{ROKU_ECP_PORT}/query/device-info"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            xml_data = resp.read()
        root = ET.fromstring(xml_data)
        user_name = (root.findtext("user-device-name") or "").strip()
        friendly_name = (root.findtext("friendly-device-name") or "").strip()
        model_name = (root.findtext("model-name") or "").strip()
        name = user_name or friendly_name or model_name
        if name:
            info["name"] = name
        if model_name:
            info["model"] = model_name
    except Exception:
        pass
    return info


def discover_rokus(timeout: float = 2.5) -> list[dict[str, str]]:
    """Discover Roku devices on the local network via SSDP M-SEARCH."""
    ssdp_request = (
        "M-SEARCH * HTTP/1.1\r\n"
        "HOST: 239.255.255.250:1900\r\n"
        'MAN: "ssdp:discover"\r\n'
        "MX: 2\r\n"
        "ST: roku:ecp\r\n"
        "\r\n"
    ).encode("utf-8")

    found_ips: set[str] = set()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.settimeout(0.5)

    try:
        sock.sendto(ssdp_request, ("239.255.255.250", 1900))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            text = data.decode("utf-8", errors="ignore")
            loc_match = re.search(r"(?im)^LOCATION:\s*http://([^:/\r\n]+)", text)
            if loc_match:
                found_ips.add(loc_match.group(1).strip())
            elif addr and addr[0]:
                found_ips.add(addr[0])
    except OSError:
        pass
    finally:
        sock.close()

    devices = [query_roku_device_info(ip) for ip in sorted(found_ips)]
    return devices


def detect_video_format(stream_url: str, ext: str = "", protocol: str = "") -> str:
    """Map yt-dlp format/protocol info to Roku Play On Roku's videoFormat parameter."""
    lower_url = stream_url.lower()
    lower_ext = (ext or "").lower()
    lower_proto = (protocol or "").lower()

    if "m3u8" in lower_proto or ".m3u8" in lower_url or lower_ext == "m3u8":
        return "hls"
    if "dash" in lower_proto or ".mpd" in lower_url or lower_ext == "mpd":
        return "dash"
    if lower_ext in {"mp4", "m4v", "mov"}:
        return "mp4"
    if lower_ext in {"mkv", "webm"}:
        return "mkv"
    return "mp4"


def _extract_with_python_api(page_url: str, format_selector: str) -> dict[str, Any]:
    import yt_dlp  # type: ignore

    ydl_opts = {
        "format": format_selector,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(page_url, download=False)
        if not info:
            raise RuntimeError("yt-dlp did not return any stream info.")
        if "entries" in info and info["entries"]:
            info = next((e for e in info["entries"] if e), None)
            if not info:
                raise RuntimeError("Playlist contained no playable entries.")
        return info


def _extract_with_cli(page_url: str, format_selector: str) -> dict[str, Any]:
    yt_dlp_bin = shutil.which("yt-dlp")
    if not yt_dlp_bin:
        raise RuntimeError(
            "yt-dlp is not installed. Install it with `pip install yt-dlp` "
            "(or install the `yt-dlp` binary on your PATH) and restart."
        )

    cmd = [
        yt_dlp_bin,
        "--dump-single-json",
        "--no-playlist",
        "--no-warnings",
        "-f",
        format_selector,
        page_url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "yt-dlp failed").strip()
        raise RuntimeError(f"yt-dlp error: {err}")

    info = json.loads(proc.stdout)
    if "entries" in info and info["entries"]:
        info = next((e for e in info["entries"] if e), None)
        if not info:
            raise RuntimeError("Playlist contained no playable entries.")
    return info


def extract_stream(page_url: str, quality_mode: str = "auto") -> dict[str, Any]:
    """Use yt-dlp (Python module if available, else CLI) to extract a direct stream URL."""
    parsed = urllib.parse.urlparse(page_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Please enter a valid http:// or https:// URL.")

    format_selector = FORMAT_SELECTORS.get(quality_mode, FORMAT_SELECTORS["auto"])

    try:
        info = _extract_with_python_api(page_url, format_selector)
    except ImportError:
        info = _extract_with_cli(page_url, format_selector)

    # yt-dlp puts the selected stream URL on `url`, or in `requested_formats` if merged
    stream_url = info.get("url")
    ext = info.get("ext", "")
    protocol = info.get("protocol", "")
    headers = dict(info.get("http_headers") or {})
    resolution = info.get("resolution") or (
        f"{info.get('width')}x{info.get('height')}"
        if info.get("width") and info.get("height")
        else ""
    )

    if not stream_url and info.get("requested_formats"):
        # Fallback if yt-dlp chose split streams despite format selector
        chosen = info["requested_formats"][0]
        stream_url = chosen.get("url")
        ext = chosen.get("ext", ext)
        protocol = chosen.get("protocol", protocol)
        headers = dict(chosen.get("http_headers") or headers)

    if not stream_url:
        raise RuntimeError("Could not find a direct video stream URL for that page.")

    video_format = detect_video_format(stream_url, ext=ext, protocol=protocol)

    return {
        "title": info.get("title") or "Untitled Video",
        "stream_url": stream_url,
        "video_format": video_format,
        "ext": ext,
        "protocol": protocol,
        "resolution": resolution,
        "thumbnail": info.get("thumbnail") or "",
        "duration": info.get("duration"),
        "http_headers": headers,
    }


def register_proxy_stream(stream_info: dict[str, Any]) -> str:
    """Register a stream in memory for local proxying to Roku."""
    stream_id = uuid.uuid4().hex[:12]
    with PROXY_LOCK:
        if len(PROXY_STREAMS) >= MAX_PROXY_STREAMS:
            oldest_key = next(iter(PROXY_STREAMS))
            PROXY_STREAMS.pop(oldest_key, None)
        PROXY_STREAMS[stream_id] = {
            "url": stream_info["stream_url"],
            "headers": stream_info.get("http_headers") or {},
            "video_format": stream_info.get("video_format", "mp4"),
            "created_at": time.time(),
        }
    return stream_id


def extract_youtube_id(page_url: str) -> str | None:
    """Extract a YouTube video ID from common youtube.com / youtu.be URLs."""
    parsed = urllib.parse.urlparse(page_url.strip())
    host = (parsed.hostname or "").lower()
    if host.startswith("www.") or host.startswith("m."):
        host = host.split(".", 1)[1]

    video_id = None
    if host == "youtu.be":
        parts = [p for p in parsed.path.split("/") if p]
        if parts:
            video_id = parts[0]
    elif host == "youtube.com":
        if parsed.path == "/watch":
            qs = urllib.parse.parse_qs(parsed.query)
            video_id = (qs.get("v") or [None])[0]
        else:
            m = re.match(r"^/(?:shorts|live|embed)/([A-Za-z0-9_-]{11})", parsed.path)
            if m:
                video_id = m.group(1)

    if video_id and re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        return video_id
    return None


def cast_youtube_to_roku(roku_ip: str, video_id: str) -> None:
    """Launch a YouTube video directly in Roku's native YouTube channel (837)."""
    roku_ip = validate_ip(roku_ip)
    params = urllib.parse.urlencode({"contentId": video_id, "mediaType": "live"})
    # Roku's YouTube channel accepts contentId=<id> via /launch/837
    ecp_url = f"http://{roku_ip}:{ROKU_ECP_PORT}/launch/{YOUTUBE_ROKU_APP_ID}?contentId={urllib.parse.quote(video_id)}"
    req = urllib.request.Request(ecp_url, data=b"", method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status >= 400:
                raise RuntimeError(f"Roku returned HTTP {resp.status}")
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            raise RuntimeError(
                "Roku rejected the request (HTTP 403). On your Roku, go to "
                "Settings -> System -> Advanced system settings -> Control by mobile apps "
                "and set it to 'Enabled' or 'Permissive'."
            ) from exc
        raise RuntimeError(f"Roku ECP error (HTTP {exc.code}): {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Could not reach Roku at {roku_ip}:{ROKU_ECP_PORT} ({exc.reason}). "
            "Verify the IP and ensure both devices are on the same network."
        ) from exc


def cast_to_roku(roku_ip: str, stream_url: str, title: str, video_format: str) -> None:
    """Send a direct video stream URL to Roku via ECP Play On Roku (15985)."""
    roku_ip = validate_ip(roku_ip)
    params = urllib.parse.urlencode(
        {
            "t": "v",
            "u": stream_url,
            "k": "(null)",
            "videoName": title[:120],
            "videoFormat": video_format,
        }
    )
    ecp_url = f"http://{roku_ip}:{ROKU_ECP_PORT}/input/{PLAY_ON_ROKU_APP_ID}?{params}"
    req = urllib.request.Request(ecp_url, data=b"", method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status >= 400:
                raise RuntimeError(f"Roku returned HTTP {resp.status}")
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            raise RuntimeError(
                "Roku rejected the request (HTTP 403). On your Roku, go to "
                "Settings -> System -> Advanced system settings -> Control by mobile apps "
                "and set it to 'Enabled' or 'Permissive'."
            ) from exc
        raise RuntimeError(f"Roku ECP error (HTTP {exc.code}): {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Could not reach Roku at {roku_ip}:{ROKU_ECP_PORT} ({exc.reason}). "
            "Verify the IP and ensure both devices are on the same network."
        ) from exc


def send_roku_keypress(roku_ip: str, key: str) -> None:
    roku_ip = validate_ip(roku_ip)
    if key not in ALLOWED_ROKU_KEYS:
        raise ValueError(f"Unsupported Roku key: {key!r}")
    url = f"http://{roku_ip}:{ROKU_ECP_PORT}/keypress/{urllib.parse.quote(key)}"
    req = urllib.request.Request(url, data=b"", method="POST")
    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            if resp.status >= 400:
                raise RuntimeError(f"Roku returned HTTP {resp.status}")
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not send keypress to Roku at {roku_ip}: {exc.reason}") from exc


HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Roku Stream Caster</title>
  <style>
    :root {
      --bg: #0f1117;
      --card: #181b24;
      --border: #2a2f3d;
      --text: #eef1f7;
      --muted: #9aa3b2;
      --accent: #7c4dff;
      --accent-hover: #6b38fb;
      --ok: #2ecc71;
      --err: #ff5c6c;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      min-height: 100vh;
      display: flex;
      justify-content: center;
      padding: 28px 16px;
    }
    .container {
      width: 100%;
      max-width: 680px;
      display: flex;
      flex-direction: column;
      gap: 18px;
    }
    h1 {
      margin: 0;
      font-size: 1.55rem;
      display: flex;
      align-items: center;
      gap: 10px;
    }
    .subtitle {
      margin: 4px 0 0;
      color: var(--muted);
      font-size: 0.92rem;
    }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 18px;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    label {
      display: block;
      font-size: 0.85rem;
      color: var(--muted);
      margin-bottom: 6px;
      font-weight: 500;
    }
    input[type="text"], input[type="url"], select {
      width: 100%;
      padding: 10px 12px;
      border-radius: 9px;
      border: 1px solid var(--border);
      background: #10131a;
      color: var(--text);
      font-size: 0.95rem;
      outline: none;
    }
    input:focus, select:focus {
      border-color: var(--accent);
    }
    .row {
      display: flex;
      gap: 10px;
      align-items: flex-end;
      flex-wrap: wrap;
    }
    .grow { flex: 1; min-width: 200px; }
    button {
      border: none;
      border-radius: 9px;
      padding: 10px 16px;
      font-size: 0.93rem;
      font-weight: 600;
      cursor: pointer;
      transition: background 0.15s, opacity 0.15s;
    }
    button:disabled { opacity: 0.55; cursor: not-allowed; }
    .btn-primary {
      background: var(--accent);
      color: #fff;
    }
    .btn-primary:hover:not(:disabled) { background: var(--accent-hover); }
    .btn-secondary {
      background: #262b38;
      color: var(--text);
      border: 1px solid var(--border);
    }
    .btn-secondary:hover:not(:disabled) { background: #313748; }
    .checkbox-row {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 0.88rem;
      color: var(--muted);
      cursor: pointer;
      user-select: none;
    }
    .checkbox-row input { width: auto; accent-color: var(--accent); }
    .status {
      padding: 10px 12px;
      border-radius: 9px;
      font-size: 0.9rem;
      display: none;
      line-height: 1.4;
      word-break: break-word;
    }
    .status.show { display: block; }
    .status.info { background: #1c2438; border: 1px solid #30446e; color: #b7d0ff; }
    .status.ok { background: #142a1f; border: 1px solid #245c3e; color: #8af0b4; }
    .status.err { background: #2e161b; border: 1px solid #6e2835; color: #ff9aa5; }
    .now-playing {
      display: none;
      gap: 14px;
      align-items: flex-start;
    }
    .now-playing.show { display: flex; }
    .thumb {
      width: 120px;
      height: 68px;
      object-fit: cover;
      border-radius: 8px;
      background: #10131a;
      border: 1px solid var(--border);
      flex-shrink: 0;
    }
    .meta { min-width: 0; flex: 1; }
    .meta-title { font-weight: 600; font-size: 0.98rem; margin-bottom: 4px; }
    .meta-sub { font-size: 0.82rem; color: var(--muted); margin-bottom: 6px; }
    .stream-url {
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 0.76rem;
      color: #a9b4c9;
      background: #10131a;
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 6px 8px;
      overflow-x: auto;
      white-space: nowrap;
    }
    .remote-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(96px, 1fr));
      gap: 8px;
    }
    .hint {
      font-size: 0.8rem;
      color: var(--muted);
      line-height: 1.45;
    }
  </style>
</head>
<body>
  <div class="container">
    <div>
      <h1>Roku Stream Caster</h1>
      <p class="subtitle">Paste a website URL, extract the direct video stream with <code>yt-dlp</code>, and cast it to your Roku.</p>
    </div>

    <div class="card">
      <div class="row">
        <div class="grow">
          <label for="rokuSelect">Discovered Roku Devices</label>
          <select id="rokuSelect">
            <option value="">Click "Scan Network" or enter IP manually</option>
          </select>
        </div>
        <button id="scanBtn" class="btn-secondary" type="button">Scan Network</button>
      </div>

      <div>
        <label for="rokuIp">Roku IP Address</label>
        <input id="rokuIp" type="text" placeholder="e.g. 192.168.1.42" autocomplete="off" />
      </div>
    </div>

    <div class="card">
      <div>
        <label for="videoUrl">Website or Video URL</label>
        <input id="videoUrl" type="url" placeholder="https://..." autocomplete="off" />
      </div>

      <div class="row">
        <div class="grow">
          <label for="qualityMode">Stream Format Preference</label>
          <select id="qualityMode">
            <option value="auto">Auto (Best Roku-compatible MP4 or HLS)</option>
            <option value="mp4">Prefer Direct MP4</option>
            <option value="hls">Prefer HLS (.m3u8)</option>
          </select>
        </div>
      </div>

      <label class="checkbox-row">
        <input id="directMode" type="checkbox" />
        <span>Direct stream URL (skip yt-dlp — use for raw .mp4 or .m3u8 links)</span>
      </label>

      <label class="checkbox-row">
        <input id="useProxy" type="checkbox" />
        <span>Proxy stream through this computer (use if the site requires Referer/User-Agent headers)</span>
      </label>

      <div id="refererWrap" style="display:none">
        <label for="customReferer">Optional Referer Header (for direct/proxied streams)</label>
        <input id="customReferer" type="url" placeholder="https://example.com/" autocomplete="off" />
      </div>

      <div class="row">
        <button id="castBtn" class="btn-primary" type="button">Extract &amp; Cast to Roku</button>
        <button id="extractBtn" class="btn-secondary" type="button">Extract Only</button>
      </div>

      <div id="statusBox" class="status"></div>

      <div id="nowPlaying" class="now-playing">
        <img id="thumbImg" class="thumb" alt="" style="display:none" />
        <div class="meta">
          <div id="metaTitle" class="meta-title"></div>
          <div id="metaSub" class="meta-sub"></div>
          <div id="streamUrlBox" class="stream-url"></div>
        </div>
      </div>
    </div>

    <div class="card">
      <label style="margin:0">Roku Playback Controls</label>
      <div class="remote-grid">
        <button class="btn-secondary" type="button" data-key="Rev">&#9194; Rewind</button>
        <button class="btn-secondary" type="button" data-key="Play">&#9199; Play / Pause</button>
        <button class="btn-secondary" type="button" data-key="Fwd">&#9193; Forward</button>
        <button class="btn-secondary" type="button" data-key="Back">&#8617; Back</button>
        <button class="btn-secondary" type="button" data-key="Home">&#8962; Home</button>
        <button class="btn-secondary" type="button" data-key="VolumeDown">Vol -</button>
        <button class="btn-secondary" type="button" data-key="VolumeMute">Mute</button>
        <button class="btn-secondary" type="button" data-key="VolumeUp">Vol +</button>
      </div>
      <div class="hint">
        Tip: If casting returns a 403 error, enable <strong>Settings &rarr; System &rarr; Advanced system settings &rarr; Control by mobile apps</strong> on your Roku.
      </div>
    </div>
  </div>

  <script>
    const rokuSelect = document.getElementById('rokuSelect');
    const rokuIpInput = document.getElementById('rokuIp');
    const videoUrlInput = document.getElementById('videoUrl');
    const qualityModeSelect = document.getElementById('qualityMode');
    const directModeCheckbox = document.getElementById('directMode');
    const useProxyCheckbox = document.getElementById('useProxy');
    const refererWrap = document.getElementById('refererWrap');
    const customRefererInput = document.getElementById('customReferer');

    function updateRefererVisibility() {
      refererWrap.style.display = (directModeCheckbox.checked || useProxyCheckbox.checked) ? 'block' : 'none';
    }
    directModeCheckbox.addEventListener('change', updateRefererVisibility);
    useProxyCheckbox.addEventListener('change', updateRefererVisibility);
    const scanBtn = document.getElementById('scanBtn');
    const castBtn = document.getElementById('castBtn');
    const extractBtn = document.getElementById('extractBtn');
    const statusBox = document.getElementById('statusBox');
    const nowPlaying = document.getElementById('nowPlaying');
    const thumbImg = document.getElementById('thumbImg');
    const metaTitle = document.getElementById('metaTitle');
    const metaSub = document.getElementById('metaSub');
    const streamUrlBox = document.getElementById('streamUrlBox');

    // Restore last Roku IP
    const savedIp = localStorage.getItem('roku_caster_ip');
    if (savedIp) rokuIpInput.value = savedIp;

    rokuIpInput.addEventListener('change', () => {
      localStorage.setItem('roku_caster_ip', rokuIpInput.value.trim());
    });

    rokuSelect.addEventListener('change', () => {
      if (rokuSelect.value) {
        rokuIpInput.value = rokuSelect.value;
        localStorage.setItem('roku_caster_ip', rokuSelect.value);
      }
    });

    function setStatus(msg, kind = 'info') {
      statusBox.textContent = msg;
      statusBox.className = 'status show ' + kind;
    }

    function showMediaInfo(data) {
      metaTitle.textContent = data.title || 'Untitled Video';
      const parts = [];
      if (data.video_format) parts.push('Format: ' + data.video_format.toUpperCase());
      if (data.resolution) parts.push(data.resolution);
      if (data.proxied) parts.push('Proxied via this PC');
      metaSub.textContent = parts.join(' • ');
      streamUrlBox.textContent = data.cast_url || data.stream_url || '';
      if (data.thumbnail) {
        thumbImg.src = data.thumbnail;
        thumbImg.style.display = 'block';
      } else {
        thumbImg.style.display = 'none';
      }
      nowPlaying.classList.add('show');
    }

    async function scanRokus() {
      scanBtn.disabled = true;
      scanBtn.textContent = 'Scanning...';
      setStatus('Scanning local network for Roku devices...', 'info');
      try {
        const res = await fetch('/api/discover');
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Discovery failed');
        rokuSelect.innerHTML = '';
        if (!data.devices.length) {
          rokuSelect.innerHTML = '<option value="">No Roku devices found (enter IP manually)</option>';
          setStatus('No Roku devices answered SSDP discovery. You can still enter the Roku IP manually.', 'info');
        } else {
          for (const d of data.devices) {
            const opt = document.createElement('option');
            opt.value = d.ip;
            opt.textContent = d.model ? `${d.name} (${d.model} - ${d.ip})` : `${d.name} (${d.ip})`;
            rokuSelect.appendChild(opt);
          }
          if (!rokuIpInput.value.trim()) {
            rokuIpInput.value = data.devices[0].ip;
            localStorage.setItem('roku_caster_ip', data.devices[0].ip);
          }
          setStatus(`Found ${data.devices.length} Roku device(s).`, 'ok');
        }
      } catch (err) {
        setStatus(err.message, 'err');
      } finally {
        scanBtn.disabled = false;
        scanBtn.textContent = 'Scan Network';
      }
    }

    async function runCast(doCast) {
      const url = videoUrlInput.value.trim();
      const rokuIp = rokuIpInput.value.trim();
      if (!url) {
        setStatus('Please paste a website or video URL first.', 'err');
        return;
      }
      if (doCast && !rokuIp) {
        setStatus('Please scan for a Roku or enter its IP address.', 'err');
        return;
      }

      castBtn.disabled = true;
      extractBtn.disabled = true;
      setStatus(doCast ? 'Extracting video stream with yt-dlp and casting to Roku...' : 'Extracting video stream with yt-dlp...', 'info');

      try {
        const res = await fetch(doCast ? '/api/cast' : '/api/extract', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            url,
            roku_ip: rokuIp,
            quality_mode: qualityModeSelect.value,
            direct_mode: directModeCheckbox.checked,
            use_proxy: useProxyCheckbox.checked,
            referer: customRefererInput.value.trim(),
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Request failed');

        showMediaInfo(data);
        if (doCast) {
          localStorage.setItem('roku_caster_ip', rokuIp);
          setStatus(`Casting "${data.title}" to Roku (${rokuIp})!`, 'ok');
        } else {
          setStatus(`Extracted direct stream for "${data.title}".`, 'ok');
        }
      } catch (err) {
        setStatus(err.message, 'err');
      } finally {
        castBtn.disabled = false;
        extractBtn.disabled = false;
      }
    }

    scanBtn.addEventListener('click', scanRokus);
    castBtn.addEventListener('click', () => runCast(true));
    extractBtn.addEventListener('click', () => runCast(false));

    videoUrlInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') runCast(true);
    });

    document.querySelectorAll('[data-key]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const rokuIp = rokuIpInput.value.trim();
        if (!rokuIp) {
          setStatus('Enter or select a Roku IP first.', 'err');
          return;
        }
        try {
          const res = await fetch('/api/keypress', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ roku_ip: rokuIp, key: btn.dataset.key }),
          });
          const data = await res.json();
          if (!res.ok) throw new Error(data.error || 'Keypress failed');
        } catch (err) {
          setStatus(err.message, 'err');
        }
      });
    });

    // Auto-scan once on load
    scanRokus();
  </script>
</body>
</html>
"""


class RokuCasterHandler(BaseHTTPRequestHandler):
    server_version = "RokuCaster/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write(f"[{self.log_date_time_string()}] {self.address_string()} - {format % args}\n")

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0 or length > 1_048_576:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)

        if parsed.path in {"/", "/index.html"}:
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path == "/api/discover":
            devices = discover_rokus()
            self._send_json(200, {"devices": devices})
            return

        if parsed.path.startswith("/proxy/"):
            stream_id = parsed.path[len("/proxy/") :].split("/")[0]
            self._handle_proxy(stream_id, head_only=False)
            return

        self.send_error(404, "Not Found")

    def do_HEAD(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/proxy/"):
            stream_id = parsed.path[len("/proxy/") :].split("/")[0]
            self._handle_proxy(stream_id, head_only=True)
            return
        self.send_error(404, "Not Found")

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        try:
            body = self._read_json_body()
        except json.JSONDecodeError:
            self._send_json(400, {"error": "Invalid JSON body."})
            return

        if parsed.path == "/api/extract":
            self._handle_extract_or_cast(body, do_cast=False)
            return

        if parsed.path == "/api/cast":
            self._handle_extract_or_cast(body, do_cast=True)
            return

        if parsed.path == "/api/keypress":
            roku_ip = str(body.get("roku_ip", "")).strip()
            key = str(body.get("key", "")).strip()
            try:
                send_roku_keypress(roku_ip, key)
                self._send_json(200, {"ok": True})
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return

        self.send_error(404, "Not Found")

    def _handle_extract_or_cast(self, body: dict[str, Any], do_cast: bool) -> None:
        page_url = str(body.get("url", "")).strip()
        roku_ip = str(body.get("roku_ip", "")).strip()
        quality_mode = str(body.get("quality_mode", "auto")).strip()
        direct_mode = bool(body.get("direct_mode", False))
        use_proxy = bool(body.get("use_proxy", False))
        custom_referer = str(body.get("referer", "")).strip()

        try:
            # Fast-path YouTube links directly to Roku's native YouTube channel (full HD/4K + audio)
            yt_id = None if direct_mode else extract_youtube_id(page_url)
            if yt_id and do_cast:
                cast_youtube_to_roku(roku_ip=roku_ip, video_id=yt_id)
                self._send_json(
                    200,
                    {
                        "title": f"YouTube Video ({yt_id})",
                        "stream_url": page_url,
                        "cast_url": f"roku://youtube/{yt_id}",
                        "video_format": "youtube",
                        "resolution": "Native YouTube App",
                        "thumbnail": f"https://i.ytimg.com/vi/{yt_id}/hqdefault.jpg",
                        "proxied": False,
                    },
                )
                return

            if direct_mode:
                parsed = urllib.parse.urlparse(page_url)
                if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                    raise ValueError("Please enter a valid http:// or https:// stream URL.")
                headers: dict[str, str] = {}
                if custom_referer:
                    headers["Referer"] = custom_referer
                info = {
                    "title": parsed.path.rsplit("/", 1)[-1] or "Direct Stream",
                    "stream_url": page_url,
                    "video_format": detect_video_format(page_url),
                    "ext": "",
                    "protocol": "",
                    "resolution": "Direct URL",
                    "thumbnail": "",
                    "http_headers": headers,
                }
            else:
                info = extract_stream(page_url, quality_mode=quality_mode)
                if custom_referer:
                    info.setdefault("http_headers", {})["Referer"] = custom_referer

            cast_url = info["stream_url"]
            proxied = False

            if use_proxy and do_cast:
                roku_ip = validate_ip(roku_ip)
                stream_id = register_proxy_stream(info)
                local_ip = get_local_ip_for_target(roku_ip)
                port = self.server.server_port  # type: ignore[attr-defined]
                ext = "m3u8" if info["video_format"] == "hls" else (info["ext"] or "mp4")
                cast_url = f"http://{local_ip}:{port}/proxy/{stream_id}/stream.{ext}"
                proxied = True

            if do_cast:
                cast_to_roku(
                    roku_ip=roku_ip,
                    stream_url=cast_url,
                    title=info["title"],
                    video_format=info["video_format"],
                )

            self._send_json(
                200,
                {
                    "title": info["title"],
                    "stream_url": info["stream_url"],
                    "cast_url": cast_url,
                    "video_format": info["video_format"],
                    "resolution": info["resolution"],
                    "thumbnail": info["thumbnail"],
                    "proxied": proxied,
                },
            )
        except Exception as exc:
            self._send_json(400, {"error": str(exc)})

    def _handle_proxy(self, stream_id: str, head_only: bool = False) -> None:
        with PROXY_LOCK:
            entry = PROXY_STREAMS.get(stream_id)
        if not entry:
            self.send_error(404, "Proxied stream not found or expired")
            return

        upstream_headers = {
            k: v
            for k, v in (entry.get("headers") or {}).items()
            if k.lower() not in {"host", "accept-encoding"}
        }
        range_header = self.headers.get("Range")
        if range_header:
            upstream_headers["Range"] = range_header

        req = urllib.request.Request(
            entry["url"],
            headers=upstream_headers,
            method="HEAD" if head_only else "GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as upstream:
                self.send_response(upstream.status)
                for header_name in (
                    "Content-Type",
                    "Content-Length",
                    "Content-Range",
                    "Accept-Ranges",
                ):
                    val = upstream.headers.get(header_name)
                    if val:
                        self.send_header(header_name, val)
                self.end_headers()

                if head_only:
                    return

                while True:
                    chunk = upstream.read(65536)
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        break
        except urllib.error.HTTPError as exc:
            self.send_error(exc.code, html.escape(str(exc.reason)))
        except Exception as exc:
            self.send_error(502, f"Proxy error: {exc}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Local web UI to extract video streams with yt-dlp and cast them to Roku."
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Interface to bind to (default: 0.0.0.0 so Roku can reach the local proxy).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8088,
        help="Port for the local web interface (default: 8088).",
    )
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), RokuCasterHandler)
    print(f"Roku Stream Caster running at http://localhost:{args.port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
