#!/usr/bin/env python3
"""
Universal LAN Stream Caster
A local web interface to extract and cast video streams to Roku, Chromecast, Apple TV, and Fire TV devices on your LAN.

Supported sources:
- yt-dlp (1,000+ VOD sites)
- Streamlink (live streams like Twitch, Kick, YouTube Live, public TV)
- Native Roku channel deep-linking (YouTube, Vimeo, Tubi)
- Local video files (direct HTTP Range streaming + automatic ffmpeg HLS remuxing)
- IPTV / M3U playlists (searchable channel browser)
- Direct .mp4 / .m3u8 URLs (with optional local HTTP header proxy)
- Optional Playwright headless browser stream detector (for JS-rendered HTML5 players)
"""

from __future__ import annotations

import argparse
import atexit
import html
import io
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
import zipfile
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import device_backends as backends
from state_store import StateStore

STATE_STORE = StateStore()

APP_VERSION = "2.3.1"
BUILD_NUMBER = "2026.12.25.7"
ROKU_ECP_PORT = 8060
PLAY_ON_ROKU_APP_ID = "15985"

# Well-known Roku channel IDs for native deep-linking
ROKU_NATIVE_APPS = {
    "youtube": "837",
    "vimeo": "13842",
    "tubi": "41468",
}

VIDEO_EXTENSIONS = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".ts", ".flv", ".wmv"}
DIRECT_ROKU_EXTENSIONS = {".mp4", ".m4v", ".mov"}

# In-memory registries
PROXY_STREAMS: dict[str, dict[str, Any]] = {}
LOCAL_FILES: dict[str, Path] = {}
SUBTITLE_FILES: dict[str, bytes] = {}
REGISTRY_LOCK = threading.Lock()
MAX_REGISTRY_ITEMS = 30
AUTH_TOKENS: set[str] = set()
MAX_AUTH_TOKENS = 50
PIN_FAILURES: dict[str, tuple[int, float]] = {}  # client_ip -> (fail_count, locked_until)
PIN_MAX_ATTEMPTS = 5
PIN_LOCKOUT_SECONDS = 60.0
LAN_PIN: str | None = None
HW_ENCODER_CACHE: str | None = None
FORMAT_ID_RE = re.compile(r"^[A-Za-z0-9._+-]{1,40}$")

# yt-dlp format selector favoring single-file H.264/AAC MP4 or HLS streams that Roku supports natively.
FORMAT_SELECTORS = {
    "auto": (
        "best[ext=mp4][vcodec^=avc1][acodec!=none]/"
        "best[ext=mp4][acodec!=none][vcodec!=none]/"
        "best[protocol^=m3u8][acodec!=none][vcodec!=none]/"
        "best[protocol^=m3u8]/"
        "best[acodec!=none][vcodec!=none]/"
        "bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
        "bestvideo+bestaudio/"
        "best"
    ),
    "mp4": (
        "best[ext=mp4][vcodec^=avc1][acodec!=none]/"
        "best[ext=mp4][acodec!=none][vcodec!=none]/"
        "bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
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


# ---------------------------------------------------------------------------
# Capabilities & Helpers
# ---------------------------------------------------------------------------

def detect_hw_encoder() -> str:
    """Detect available hardware H.264 encoder (nvenc, vaapi, qsv), else 'libx264'."""
    global HW_ENCODER_CACHE
    if HW_ENCODER_CACHE is not None:
        return HW_ENCODER_CACHE
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        HW_ENCODER_CACHE = "libx264"
        return HW_ENCODER_CACHE
    try:
        out = subprocess.check_output(
            [ffmpeg_bin, "-hide_banner", "-encoders"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        if "h264_nvenc" in out and Path("/dev/nvidia0").exists():
            HW_ENCODER_CACHE = "h264_nvenc"
        elif "h264_vaapi" in out and Path("/dev/dri/renderD128").exists():
            HW_ENCODER_CACHE = "h264_vaapi"
        elif "h264_qsv" in out and Path("/dev/dri/renderD128").exists():
            HW_ENCODER_CACHE = "h264_qsv"
        else:
            HW_ENCODER_CACHE = "libx264"
    except Exception:
        HW_ENCODER_CACHE = "libx264"
    return HW_ENCODER_CACHE


def get_capabilities() -> dict[str, Any]:
    has_ytdlp = bool(shutil.which("yt-dlp"))
    if not has_ytdlp:
        try:
            import yt_dlp  # noqa: F401
            has_ytdlp = True
        except ImportError:
            pass

    has_streamlink = bool(shutil.which("streamlink"))
    if not has_streamlink:
        try:
            import streamlink  # noqa: F401
            has_streamlink = True
        except ImportError:
            pass

    has_playwright = False
    try:
        import playwright  # noqa: F401
        has_playwright = True
    except ImportError:
        pass

    caps: dict[str, Any] = {
        "version": APP_VERSION,
        "build": BUILD_NUMBER,
        "yt_dlp": has_ytdlp,
        "streamlink": has_streamlink,
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "hw_encoder": detect_hw_encoder(),
        "playwright": has_playwright,
        "vlc_plugin_installed": is_vlc_plugin_installed(),
        "firefox_manifest_path": str(get_firefox_manifest_path()),
    }
    caps.update(backends.get_device_capabilities())
    return caps


def get_firefox_extension_dir() -> Path:
    return Path(__file__).resolve().parent / "extension-firefox"


def get_firefox_manifest_path() -> Path:
    return get_firefox_extension_dir() / "manifest.json"


def build_firefox_xpi_bytes() -> bytes:
    """Package extension-firefox/ into an in-memory .xpi WebExtension archive."""
    ext_dir = get_firefox_extension_dir().resolve()
    if not (ext_dir / "manifest.json").is_file():
        raise FileNotFoundError(f"Bundled Firefox extension not found at {ext_dir}")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(ext_dir.rglob("*")):
            if file_path.is_symlink() or not file_path.is_file():
                continue
            if any(part.startswith(".") for part in file_path.relative_to(ext_dir).parts):
                continue
            rel = file_path.relative_to(ext_dir).as_posix()
            zf.write(file_path, arcname=rel)
    return buf.getvalue()


def get_vlc_extension_dirs() -> list[Path]:
    """Return standard VLC lua/extensions directories for the current OS."""
    home = Path.home()
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else (home / "AppData" / "Roaming")
        return [base / "vlc" / "lua" / "extensions"]
    if sys.platform == "darwin":
        return [home / "Library" / "Application Support" / "org.videolan.vlc" / "lua" / "extensions"]
    dirs = [home / ".local" / "share" / "vlc" / "lua" / "extensions"]
    flatpak_root = home / ".var" / "app" / "org.videolan.VLC"
    if flatpak_root.exists() or shutil.which("flatpak"):
        dirs.append(flatpak_root / "data" / "vlc" / "lua" / "extensions")
    return dirs


def is_vlc_plugin_installed() -> bool:
    return any((d / "universal_lan_caster.lua").is_file() for d in get_vlc_extension_dirs())


def install_vlc_plugin() -> dict[str, Any]:
    src = Path(__file__).resolve().parent / "vlc-extension" / "universal_lan_caster.lua"
    if not src.is_file():
        raise FileNotFoundError(f"Bundled VLC extension not found at {src}")
    installed_paths: list[str] = []
    for target_dir in get_vlc_extension_dirs():
        target_dir.mkdir(parents=True, exist_ok=True)
        dest = target_dir / "universal_lan_caster.lua"
        shutil.copy2(src, dest)
        installed_paths.append(str(dest))
    return {
        "ok": True,
        "installed_paths": installed_paths,
        "message": "VLC plugin installed! Restart VLC, then open View -> Universal LAN Stream Caster.",
    }


SAFE_MEDIA_HEADERS = {"referer", "origin", "user-agent", "accept", "accept-language"}
HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]+$")
ALLOW_LAN_UI = False


def sanitize_headers(headers: dict[str, Any] | None) -> dict[str, str]:
    """Allowlist safe media headers and strip CR/LF to prevent header injection."""
    clean: dict[str, str] = {}
    if not isinstance(headers, dict):
        return clean
    for k, v in headers.items():
        if not isinstance(k, str) or not isinstance(v, str):
            continue
        k_clean = k.strip()
        if k_clean.lower() not in SAFE_MEDIA_HEADERS or not HEADER_NAME_RE.fullmatch(k_clean):
            continue
        v_clean = v.replace("\r", "").replace("\n", "").strip()
        if v_clean:
            clean[k_clean] = v_clean[:2048]
    return clean


def validate_http_url(url_str: str, label: str = "URL") -> str:
    url_str = url_str.strip()
    parsed = urllib.parse.urlparse(url_str)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Please enter a valid http:// or https:// {label}.")
    return url_str


def validate_ip(ip_str: str) -> str:
    ip_str = ip_str.strip()
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError as exc:
        raise ValueError(f"Invalid Roku IP address: {ip_str!r}") from exc
    if not (addr.is_private or addr.is_loopback or addr.is_link_local):
        raise ValueError(f"Roku IP must be a local/private network address, got: {ip_str!r}")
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


def srt_to_vtt(srt_text: str) -> str:
    """Convert SubRip (.srt) text to WebVTT (.vtt)."""
    body = srt_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    # Convert 00:01:02,345 --> 00:01:05,678 to 00:01:02.345 --> 00:01:05.678
    body = re.sub(
        r"(\d{2}:\d{2}:\d{2}),(\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}),(\d{3})",
        r"\1.\2.\3",
        body,
    )
    return "WEBVTT\n\n" + body.strip() + "\n"


def find_sidecar_subtitle(video_path: Path) -> Path | None:
    """Locate a matching .vtt or .srt subtitle file next to a local video."""
    stem = video_path.stem
    parent = video_path.parent
    candidates = [
        parent / f"{stem}.vtt",
        parent / f"{stem}.srt",
        parent / f"{stem}.en.vtt",
        parent / f"{stem}.en.srt",
        parent / f"{stem}.eng.vtt",
        parent / f"{stem}.eng.srt",
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def register_subtitle_file(sub_path: Path) -> str:
    raw = sub_path.read_text(encoding="utf-8", errors="ignore")
    vtt = raw if sub_path.suffix.lower() == ".vtt" else srt_to_vtt(raw)
    token = uuid.uuid4().hex[:12]
    with REGISTRY_LOCK:
        if len(SUBTITLE_FILES) >= MAX_REGISTRY_ITEMS:
            SUBTITLE_FILES.pop(next(iter(SUBTITLE_FILES)), None)
        SUBTITLE_FILES[token] = vtt.encode("utf-8")
    return token


def generate_qr_svg(text: str) -> str:
    """Return an inline SVG data URI for text using segno (or empty string if unavailable)."""
    try:
        import segno  # type: ignore

        qr = segno.make(text, error="m")
        buf = io.BytesIO()
        qr.save(buf, kind="svg", scale=5, border=2, dark="#eef1f7", light="#10131a")
        return "data:image/svg+xml;utf8," + urllib.parse.quote(buf.getvalue().decode("utf-8"))
    except Exception:
        return ""


def get_primary_lan_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.168.1.1", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def detect_video_format(stream_url: str, ext: str = "", protocol: str = "") -> str:
    """Map stream/format info to Roku Play On Roku's videoFormat parameter."""
    lower_url = stream_url.lower()
    lower_ext = (ext or "").lower().lstrip(".")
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


# ---------------------------------------------------------------------------
# Roku Discovery & ECP Control
# ---------------------------------------------------------------------------

def query_roku_device_info(ip: str, timeout: float = 2.0) -> dict[str, str]:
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

    return [query_roku_device_info(ip) for ip in sorted(found_ips)]


def detect_native_roku_app(page_url: str) -> dict[str, str] | None:
    """Detect URLs that can be deep-linked directly into an official Roku channel."""
    parsed = urllib.parse.urlparse(page_url.strip())
    host = (parsed.hostname or "").lower()
    if host.startswith("www.") or host.startswith("m."):
        host = host.split(".", 1)[1]

    # YouTube
    yt_id = None
    if host == "youtu.be":
        parts = [p for p in parsed.path.split("/") if p]
        if parts:
            yt_id = parts[0]
    elif host == "youtube.com":
        if parsed.path == "/watch":
            qs = urllib.parse.parse_qs(parsed.query)
            yt_id = (qs.get("v") or [None])[0]
        else:
            m = re.match(r"^/(?:shorts|live|embed)/([A-Za-z0-9_-]{11})", parsed.path)
            if m:
                yt_id = m.group(1)
    if yt_id and re.fullmatch(r"[A-Za-z0-9_-]{11}", yt_id):
        return {
            "app_name": "YouTube",
            "app_id": ROKU_NATIVE_APPS["youtube"],
            "content_id": yt_id,
            "media_type": "",
            "title": f"YouTube Video ({yt_id})",
            "thumbnail": f"https://i.ytimg.com/vi/{yt_id}/hqdefault.jpg",
        }

    # Vimeo
    if host == "vimeo.com":
        m = re.match(r"^/(?:video/)?(\d+)", parsed.path)
        if m:
            vid = m.group(1)
            return {
                "app_name": "Vimeo",
                "app_id": ROKU_NATIVE_APPS["vimeo"],
                "content_id": vid,
                "media_type": "shortFormVideo",
                "title": f"Vimeo Video ({vid})",
                "thumbnail": "",
            }

    # Tubi
    if host == "tubitv.com":
        m = re.match(r"^/(movies|tv-shows)/(\d+)", parsed.path)
        if m:
            kind, cid = m.group(1), m.group(2)
            return {
                "app_name": "Tubi",
                "app_id": ROKU_NATIVE_APPS["tubi"],
                "content_id": cid,
                "media_type": "movie" if kind == "movies" else "episode",
                "title": f"Tubi ({cid})",
                "thumbnail": "",
            }

    return None


def _roku_post(roku_ip: str, path_and_query: str) -> None:
    roku_ip = validate_ip(roku_ip)
    ecp_url = f"http://{roku_ip}:{ROKU_ECP_PORT}{path_and_query}"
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


def launch_native_roku_app(roku_ip: str, app_info: dict[str, str]) -> None:
    params: dict[str, str] = {"contentId": app_info["content_id"]}
    if app_info.get("media_type"):
        params["mediaType"] = app_info["media_type"]
    qs = urllib.parse.urlencode(params)
    _roku_post(roku_ip, f"/launch/{app_info['app_id']}?{qs}")


def cast_to_roku(roku_ip: str, stream_url: str, title: str, video_format: str) -> None:
    params = urllib.parse.urlencode(
        {
            "t": "v",
            "u": stream_url,
            "k": "(null)",
            "videoName": title[:120],
            "videoFormat": video_format,
        }
    )
    _roku_post(roku_ip, f"/input/{PLAY_ON_ROKU_APP_ID}?{params}")


def send_roku_keypress(roku_ip: str, key: str) -> None:
    if key not in ALLOWED_ROKU_KEYS:
        raise ValueError(f"Unsupported Roku key: {key!r}")
    _roku_post(roku_ip, f"/keypress/{urllib.parse.quote(key)}")


# ---------------------------------------------------------------------------
# ffmpeg Live HLS Remuxer
# ---------------------------------------------------------------------------

def probe_media_codecs(input_path_or_url: str) -> tuple[str, str]:
    """Return (video_codec, audio_codec) via ffprobe, or ('', '') on failure."""
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return ("", "")
    try:
        proc = subprocess.run(
            [
                ffprobe_bin,
                "-v", "error",
                "-show_entries", "stream=codec_type,codec_name",
                "-of", "json",
                input_path_or_url,
            ],
            capture_output=True,
            text=True,
            timeout=8,
        )
        if proc.returncode != 0:
            return ("", "")
        data = json.loads(proc.stdout)
        vcodec = ""
        acodec = ""
        for s in data.get("streams", []):
            if s.get("codec_type") == "video" and not vcodec:
                vcodec = (s.get("codec_name") or "").lower()
            elif s.get("codec_type") == "audio" and not acodec:
                acodec = (s.get("codec_name") or "").lower()
        return (vcodec, acodec)
    except Exception:
        return ("", "")


class HlsRemuxManager:
    """Manages an on-the-fly ffmpeg HLS remux/transcode job for Roku playback."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._job_id: str | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._dir: Path | None = None
        self._log_fh: Any = None
        self._mode: str = ""
        self._encoder: str = ""
        self._started_at: float = 0.0

    def status(self) -> dict[str, Any]:
        with self._lock:
            running = self._proc is not None and self._proc.poll() is None
            return {
                "active": running,
                "job_id": self._job_id if running else None,
                "mode": self._mode if running else "",
                "encoder": self._encoder if running else "",
                "elapsed_s": int(time.time() - self._started_at) if running and self._started_at else 0,
            }

    def stop_current(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
            except Exception:
                pass
            try:
                self._proc.terminate()
                self._proc.wait(timeout=3)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except Exception:
                pass
            self._log_fh = None
        if self._dir is not None:
            shutil.rmtree(self._dir, ignore_errors=True)
            self._dir = None
        self._job_id = None

    def _read_recent_log(self, out_dir: Path) -> str:
        log_path = out_dir / "ffmpeg.log"
        try:
            return log_path.read_text(encoding="utf-8", errors="ignore")[-1000:].strip()
        except OSError:
            return ""

    def get_file(self, job_id: str, filename: str) -> Path | None:
        if "/" in filename or "\\" in filename or ".." in filename:
            return None
        if not (filename.endswith(".m3u8") or filename.endswith(".ts")):
            return None
        with self._lock:
            if job_id != self._job_id or self._dir is None:
                return None
            target = (self._dir / filename).resolve()
            if target.parent != self._dir.resolve() or not target.is_file():
                return None
            return target

    def start_job(
        self,
        video_input: str,
        audio_input: str | None = None,
        headers: dict[str, str] | None = None,
        is_local: bool = False,
        use_hw_encode: bool = False,
        burn_subtitle_path: Path | None = None,
    ) -> str:
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise RuntimeError("ffmpeg is not installed on this machine, so remuxing is unavailable.")

        if not is_local:
            video_input = validate_http_url(video_input, "video stream URL")
            if audio_input:
                audio_input = validate_http_url(audio_input, "audio stream URL")

        vcodec, acodec = ("", "")
        if is_local:
            vcodec, acodec = probe_media_codecs(video_input)

        needs_reencode = bool(burn_subtitle_path) or not (
            vcodec in {"h264", "avc1"} or (not is_local and not vcodec)
        )
        hw = detect_hw_encoder() if (use_hw_encode and needs_reencode and not burn_subtitle_path) else "libx264"

        pre_args: list[str] = []
        if not needs_reencode:
            v_args = ["-c:v", "copy"]
            used_encoder = "copy"
        elif hw == "h264_vaapi":
            pre_args = ["-vaapi_device", "/dev/dri/renderD128"]
            v_args = ["-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-qp", "23"]
            used_encoder = "h264_vaapi"
        elif hw == "h264_nvenc":
            v_args = ["-c:v", "h264_nvenc", "-preset", "p4", "-pix_fmt", "yuv420p"]
            used_encoder = "h264_nvenc"
        elif hw == "h264_qsv":
            v_args = ["-c:v", "h264_qsv", "-preset", "veryfast", "-pix_fmt", "nv12"]
            used_encoder = "h264_qsv"
        else:
            v_args = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p"]
            used_encoder = "libx264"

        if acodec == "aac":
            a_args = ["-c:a", "copy"]
        else:
            a_args = ["-c:a", "aac", "-b:a", "192k", "-ac", "2"]

        clean_headers = sanitize_headers(headers) if not is_local else {}
        header_lines = "".join(f"{k}: {v}\r\n" for k, v in clean_headers.items())

        with self._lock:
            self._stop_locked()
            job_id = uuid.uuid4().hex[:10]
            out_dir = Path(tempfile.mkdtemp(prefix=f"roku_hls_{job_id}_"))
            playlist = out_dir / "index.m3u8"
            seg_pattern = str(out_dir / "seg_%05d.ts")
            log_fh = (out_dir / "ffmpeg.log").open("wb")

            if burn_subtitle_path and burn_subtitle_path.is_file():
                sub_copy = out_dir / ("sub" + burn_subtitle_path.suffix.lower())
                shutil.copyfile(burn_subtitle_path, sub_copy)
                v_args = ["-vf", f"subtitles={sub_copy.name}"] + v_args

            cmd = [ffmpeg_bin, "-hide_banner", "-loglevel", "warning", "-y"] + pre_args
            if header_lines:
                cmd += ["-headers", header_lines]
            cmd += ["-i", video_input]

            if audio_input:
                if header_lines:
                    cmd += ["-headers", header_lines]
                cmd += ["-i", audio_input, "-map", "0:v:0", "-map", "1:a:0"]
            else:
                cmd += ["-map", "0:v:0?", "-map", "0:a:0?"]

            cmd += (
                v_args
                + a_args
                + [
                    "-f", "hls",
                    "-hls_time", "4",
                    "-hls_list_size", "0",
                    "-hls_flags", "independent_segments",
                    "-hls_segment_filename", seg_pattern,
                    str(playlist),
                ]
            )

            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=log_fh, cwd=str(out_dir))
            self._job_id = job_id
            self._proc = proc
            self._dir = out_dir
            self._log_fh = log_fh
            self._mode = "local_hls" if is_local else "web_hls"
            self._encoder = used_encoder
            self._started_at = time.time()

        # Wait until ffmpeg writes the playlist + first segment so TV can start cleanly
        deadline = time.monotonic() + 14.0
        while time.monotonic() < deadline:
            if playlist.is_file() and any(out_dir.glob("seg_*.ts")):
                return job_id
            if proc.poll() is not None:
                err = self._read_recent_log(out_dir)
                self.stop_current()
                # If hardware encoder failed, retry cleanly once with software libx264
                if use_hw_encode and used_encoder != "libx264":
                    return self.start_job(
                        video_input=video_input,
                        audio_input=audio_input,
                        headers=headers,
                        is_local=is_local,
                        use_hw_encode=False,
                        burn_subtitle_path=burn_subtitle_path,
                    )
                raise RuntimeError(f"ffmpeg failed to remux stream: {err or 'unknown error'}")
            time.sleep(0.25)

        if playlist.is_file():
            return job_id

        self.stop_current()
        raise RuntimeError("Timed out waiting for ffmpeg to prepare HLS stream.")

    def start_live_capture(self, use_hw_encode: bool = False) -> str:
        """Start an ffmpeg job reading WebM chunks from stdin and writing live HLS."""
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise RuntimeError("ffmpeg is not installed, so live tab/screen casting is unavailable.")

        hw = detect_hw_encoder() if use_hw_encode else "libx264"
        pre_args: list[str] = []
        if hw == "h264_vaapi":
            pre_args = ["-vaapi_device", "/dev/dri/renderD128"]
            v_args = ["-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-qp", "25", "-g", "48"]
            used_encoder = "h264_vaapi"
        elif hw == "h264_nvenc":
            v_args = ["-c:v", "h264_nvenc", "-preset", "p2", "-tune", "ll", "-pix_fmt", "yuv420p", "-g", "48"]
            used_encoder = "h264_nvenc"
        else:
            v_args = [
                "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
                "-pix_fmt", "yuv420p", "-g", "48", "-keyint_min", "48",
            ]
            used_encoder = "libx264"

        with self._lock:
            self._stop_locked()
            job_id = uuid.uuid4().hex[:10]
            out_dir = Path(tempfile.mkdtemp(prefix=f"roku_live_{job_id}_"))
            playlist = out_dir / "index.m3u8"
            seg_pattern = str(out_dir / "seg_%05d.ts")
            log_fh = (out_dir / "ffmpeg.log").open("wb")

            cmd = (
                [ffmpeg_bin, "-hide_banner", "-loglevel", "warning", "-y"]
                + pre_args
                + ["-fflags", "+genpts", "-i", "pipe:0"]
                + v_args
                + [
                    "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-ar", "44100",
                    "-f", "hls",
                    "-hls_time", "2",
                    "-hls_list_size", "6",
                    "-hls_flags", "delete_segments+independent_segments",
                    "-hls_segment_filename", seg_pattern,
                    str(playlist),
                ]
            )
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=log_fh,
            )
            self._job_id = job_id
            self._proc = proc
            self._dir = out_dir
            self._log_fh = log_fh
            self._mode = "live_capture"
            self._encoder = used_encoder
            self._started_at = time.time()
            return job_id

    def write_capture_chunk(self, job_id: str, chunk: bytes) -> bool:
        """Feed a WebM chunk into the active live capture ffmpeg job. Returns True when HLS is ready."""
        with self._lock:
            if job_id != self._job_id or self._proc is None or self._proc.stdin is None or self._dir is None:
                raise RuntimeError("Live capture session is not active.")
            if self._proc.poll() is not None:
                err = self._read_recent_log(self._dir)
                raise RuntimeError(f"ffmpeg live capture stopped: {err or 'process exited'}")
            try:
                self._proc.stdin.write(chunk)
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                raise RuntimeError(f"Could not write video chunk to ffmpeg: {exc}") from exc
            playlist = self._dir / "index.m3u8"
            return playlist.is_file() and any(self._dir.glob("seg_*.ts"))


HLS_MANAGER = HlsRemuxManager()
atexit.register(HLS_MANAGER.stop_current)


# ---------------------------------------------------------------------------
# Extractors: yt-dlp, Streamlink, Playwright (optional)
# ---------------------------------------------------------------------------

def _extract_ytdlp_python(page_url: str, format_selector: str) -> dict[str, Any]:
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


def _extract_ytdlp_cli(page_url: str, format_selector: str) -> dict[str, Any]:
    yt_dlp_bin = shutil.which("yt-dlp")
    if not yt_dlp_bin:
        raise RuntimeError("yt-dlp is not installed. Run `pip install yt-dlp`.")
    proc = subprocess.run(
        [
            yt_dlp_bin,
            "--dump-single-json",
            "--no-playlist",
            "--no-warnings",
            "-f", format_selector,
            page_url,
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "yt-dlp failed").strip()
        raise RuntimeError(f"yt-dlp error: {err}")
    info = json.loads(proc.stdout)
    if "entries" in info and info["entries"]:
        info = next((e for e in info["entries"] if e), None)
        if not info:
            raise RuntimeError("Playlist contained no playable entries.")
    return info


def extract_with_ytdlp(
    page_url: str,
    quality_mode: str = "auto",
    format_id: str = "",
) -> dict[str, Any]:
    if format_id:
        if not FORMAT_ID_RE.fullmatch(format_id):
            raise ValueError(f"Invalid format_id: {format_id!r}")
        format_selector = f"{format_id}+bestaudio/{format_id}"
    else:
        format_selector = FORMAT_SELECTORS.get(quality_mode, FORMAT_SELECTORS["auto"])
    try:
        info = _extract_ytdlp_python(page_url, format_selector)
    except ImportError:
        info = _extract_ytdlp_cli(page_url, format_selector)

    stream_url = info.get("url")
    audio_url = None
    ext = info.get("ext", "")
    protocol = info.get("protocol", "")
    headers = dict(info.get("http_headers") or {})
    resolution = info.get("resolution") or (
        f"{info.get('width')}x{info.get('height')}"
        if info.get("width") and info.get("height")
        else ""
    )

    if not stream_url and info.get("requested_formats"):
        req_fmts = info["requested_formats"]
        stream_url = req_fmts[0].get("url")
        ext = req_fmts[0].get("ext", ext)
        protocol = req_fmts[0].get("protocol", protocol)
        headers = dict(req_fmts[0].get("http_headers") or headers)
        if len(req_fmts) > 1:
            audio_url = req_fmts[1].get("url")

    if not stream_url:
        raise RuntimeError("yt-dlp could not find a direct video stream URL for that page.")

    return {
        "title": info.get("title") or "Untitled Video",
        "stream_url": stream_url,
        "audio_url": audio_url,
        "video_format": detect_video_format(stream_url, ext=ext, protocol=protocol),
        "ext": ext,
        "protocol": protocol,
        "resolution": resolution,
        "thumbnail": info.get("thumbnail") or "",
        "http_headers": headers,
        "source": "yt-dlp",
    }


def extract_with_streamlink(page_url: str) -> dict[str, Any]:
    """Use Streamlink to extract a live/HLS stream URL (great for Twitch, Kick, live TV)."""
    try:
        import streamlink  # type: ignore

        session = streamlink.Streamlink()
        streams = session.streams(page_url)
        if not streams:
            raise RuntimeError("Streamlink found no playable streams for that URL.")
        chosen_name = "best" if "best" in streams else next(iter(streams))
        stream_obj = streams[chosen_name]
        stream_url = getattr(stream_obj, "url", None) or stream_obj.to_url()
        headers = dict(session.http.headers) if hasattr(session, "http") else {}
        return {
            "title": f"Live Stream ({urllib.parse.urlparse(page_url).hostname or 'Streamlink'})",
            "stream_url": stream_url,
            "audio_url": None,
            "video_format": detect_video_format(stream_url),
            "ext": "m3u8" if ".m3u8" in stream_url.lower() else "mp4",
            "protocol": "m3u8" if ".m3u8" in stream_url.lower() else "http",
            "resolution": chosen_name,
            "thumbnail": "",
            "http_headers": headers,
            "source": "streamlink",
        }
    except ImportError:
        sl_bin = shutil.which("streamlink")
        if not sl_bin:
            raise RuntimeError("Streamlink is not installed. Run `pip install streamlink`.")
        proc = subprocess.run(
            [sl_bin, "--stream-url", page_url, "best"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            err = (proc.stderr or proc.stdout or "Streamlink failed").strip()
            raise RuntimeError(f"Streamlink error: {err}")
        stream_url = proc.stdout.strip().splitlines()[-1]
        return {
            "title": f"Live Stream ({urllib.parse.urlparse(page_url).hostname or 'Streamlink'})",
            "stream_url": stream_url,
            "audio_url": None,
            "video_format": detect_video_format(stream_url),
            "ext": "m3u8" if ".m3u8" in stream_url.lower() else "mp4",
            "protocol": "m3u8" if ".m3u8" in stream_url.lower() else "http",
            "resolution": "best",
            "thumbnail": "",
            "http_headers": {},
            "source": "streamlink",
        }


def extract_with_playwright(page_url: str, timeout_s: float = 15.0) -> dict[str, Any]:
    """Optional headless-browser media sniffer for JS-rendered HTML5 players."""
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. To enable the browser stream detector, run: "
            "`pip install playwright && playwright install chromium`"
        ) from exc

    found: list[dict[str, Any]] = []
    title = ""
    user_agent = ""

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context()
            page = context.new_page()

            def on_response(resp: Any) -> None:
                url = resp.url
                ctype = (resp.headers.get("content-type") or "").lower()
                lower = url.lower()
                is_hls = ".m3u8" in lower or "mpegurl" in ctype
                is_mp4 = ".mp4" in lower or "video/mp4" in ctype
                if is_hls or is_mp4:
                    req_headers = resp.request.headers or {}
                    found.append(
                        {
                            "url": url,
                            "video_format": "hls" if is_hls else "mp4",
                            "headers": {
                                k: v
                                for k, v in req_headers.items()
                                if k.lower() in {"referer", "origin", "user-agent", "cookie"}
                            },
                        }
                    )

            page.on("response", on_response)
            page.goto(page_url, wait_until="domcontentloaded", timeout=int(timeout_s * 1000))
            title = page.title() or ""
            user_agent = page.evaluate("navigator.userAgent") or ""

            # Wait briefly for JS players to request their manifest/video
            deadline = time.monotonic() + min(timeout_s, 8.0)
            while time.monotonic() < deadline and not found:
                page.wait_for_timeout(300)
        finally:
            browser.close()

    if not found:
        raise RuntimeError(
            "Playwright did not detect any .m3u8 or .mp4 stream on that page "
            "(it may require interaction, login, or use DRM)."
        )

    # Prefer HLS manifests over individual segments/mp4s
    hls_hits = [f for f in found if f["video_format"] == "hls"]
    chosen = hls_hits[0] if hls_hits else found[0]
    headers = dict(chosen["headers"])
    headers.setdefault("Referer", page_url)
    if user_agent:
        headers.setdefault("User-Agent", user_agent)

    return {
        "title": title or (urllib.parse.urlparse(page_url).hostname or "Web Video"),
        "stream_url": chosen["url"],
        "audio_url": None,
        "video_format": chosen["video_format"],
        "ext": "m3u8" if chosen["video_format"] == "hls" else "mp4",
        "protocol": "m3u8" if chosen["video_format"] == "hls" else "http",
        "resolution": "Detected via Browser",
        "thumbnail": "",
        "http_headers": headers,
        "source": "playwright",
    }


def list_available_formats(page_url: str) -> dict[str, Any]:
    """Inspect available video qualities via yt-dlp without starting playback."""
    validate_http_url(page_url)
    try:
        info = _extract_ytdlp_python(page_url, "best")
    except ImportError:
        info = _extract_ytdlp_cli(page_url, "best")

    formats_out: list[dict[str, Any]] = []
    seen_labels: set[str] = set()
    for f in reversed(info.get("formats") or []):
        fid = str(f.get("format_id") or "")
        vcodec = str(f.get("vcodec") or "none")
        acodec = str(f.get("acodec") or "none")
        if not fid or vcodec == "none":
            continue
        height = f.get("height")
        ext = str(f.get("ext") or "")
        proto = str(f.get("protocol") or "")
        res = f"{height}p" if height else str(f.get("resolution") or "video")
        has_audio = acodec != "none"
        tag = "HLS" if "m3u8" in proto else ext.upper()
        audio_tag = "" if has_audio else " (video+auto audio)"
        label = f"{res} {tag}{audio_tag} [{fid}]"
        if label in seen_labels:
            continue
        seen_labels.add(label)
        formats_out.append(
            {
                "id": fid,
                "label": label,
                "resolution": res,
                "ext": ext,
                "has_audio": has_audio,
            }
        )
        if len(formats_out) >= 20:
            break

    return {"title": info.get("title") or "Untitled Video", "formats": formats_out}


def extract_stream(
    page_url: str,
    extractor_mode: str = "auto",
    quality_mode: str = "auto",
    format_id: str = "",
) -> dict[str, Any]:
    parsed = urllib.parse.urlparse(page_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Please enter a valid http:// or https:// URL.")

    if extractor_mode == "direct":
        return {
            "title": parsed.path.rsplit("/", 1)[-1] or "Direct Stream",
            "stream_url": page_url.strip(),
            "audio_url": None,
            "video_format": detect_video_format(page_url),
            "ext": Path(parsed.path).suffix.lstrip("."),
            "protocol": "",
            "resolution": "Direct URL",
            "thumbnail": "",
            "http_headers": {},
            "source": "direct",
        }

    if extractor_mode == "streamlink":
        return extract_with_streamlink(page_url)

    if extractor_mode == "playwright":
        return extract_with_playwright(page_url)

    if extractor_mode == "ytdlp":
        return extract_with_ytdlp(page_url, quality_mode=quality_mode, format_id=format_id)

    # Auto mode: try yt-dlp first, then fall back to Streamlink
    errors: list[str] = []
    try:
        return extract_with_ytdlp(page_url, quality_mode=quality_mode, format_id=format_id)
    except Exception as exc:
        errors.append(f"yt-dlp: {exc}")

    try:
        return extract_with_streamlink(page_url)
    except Exception as exc:
        errors.append(f"streamlink: {exc}")

    raise RuntimeError("Could not extract stream. " + " | ".join(errors))


# ---------------------------------------------------------------------------
# M3U / IPTV Playlist Parser
# ---------------------------------------------------------------------------

def parse_m3u_playlist(text: str, max_items: int = 1500) -> list[dict[str, str]]:
    channels: list[dict[str, str]] = []
    current_meta: dict[str, str] | None = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#EXTINF:"):
            logo_m = re.search(r'tvg-logo="([^"]*)"', line)
            group_m = re.search(r'group-title="([^"]*)"', line)
            name = line.rsplit(",", 1)[-1].strip() if "," in line else "Untitled Channel"
            current_meta = {
                "name": name or "Untitled Channel",
                "group": group_m.group(1).strip() if group_m else "",
                "logo": logo_m.group(1).strip() if logo_m else "",
            }
        elif not line.startswith("#"):
            if line.startswith(("http://", "https://")):
                meta = current_meta or {"name": line.rsplit("/", 1)[-1] or "Stream", "group": "", "logo": ""}
                channels.append(
                    {
                        "name": meta["name"],
                        "group": meta["group"],
                        "logo": meta["logo"],
                        "url": line,
                    }
                )
                current_meta = None
                if len(channels) >= max_items:
                    break
    return channels


# ---------------------------------------------------------------------------
# Local File Registry & Proxy Registry
# ---------------------------------------------------------------------------

def register_proxy_stream(stream_info: dict[str, Any]) -> str:
    stream_id = uuid.uuid4().hex[:12]
    with REGISTRY_LOCK:
        if len(PROXY_STREAMS) >= MAX_REGISTRY_ITEMS:
            PROXY_STREAMS.pop(next(iter(PROXY_STREAMS)), None)
        PROXY_STREAMS[stream_id] = {
            "url": stream_info["stream_url"],
            "headers": stream_info.get("http_headers") or {},
            "video_format": stream_info.get("video_format", "mp4"),
        }
    return stream_id


def register_local_file(path: Path) -> str:
    token = uuid.uuid4().hex[:12]
    with REGISTRY_LOCK:
        if len(LOCAL_FILES) >= MAX_REGISTRY_ITEMS:
            LOCAL_FILES.pop(next(iter(LOCAL_FILES)), None)
        LOCAL_FILES[token] = path
    return token


def list_local_directory(dir_str: str | None) -> dict[str, Any]:
    if dir_str and dir_str.strip():
        target = Path(dir_str.strip()).expanduser()
    else:
        videos = Path.home() / "Videos"
        target = videos if videos.is_dir() else Path.home()

    if not target.exists() or not target.is_dir():
        raise ValueError(f"Directory not found: {target}")

    resolved = target.resolve()
    folders: list[dict[str, str]] = []
    files: list[dict[str, Any]] = []

    for entry in sorted(resolved.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if entry.name.startswith("."):
            continue
        try:
            if entry.is_dir():
                folders.append({"name": entry.name, "path": str(entry)})
            elif entry.is_file() and entry.suffix.lower() in VIDEO_EXTENSIONS:
                st = entry.stat()
                sub = find_sidecar_subtitle(entry)
                files.append(
                    {
                        "name": entry.name,
                        "path": str(entry),
                        "size_mb": round(st.st_size / (1024 * 1024), 1),
                        "ext": entry.suffix.lower().lstrip("."),
                        "needs_remux": entry.suffix.lower() not in DIRECT_ROKU_EXTENSIONS,
                        "subtitle": str(sub) if sub else "",
                    }
                )
        except OSError:
            continue

    parent = str(resolved.parent) if resolved.parent != resolved else ""
    return {"dir": str(resolved), "parent": parent, "folders": folders, "files": files}


TV_EPISODE_RE = re.compile(r"(?:^|[\s._-])(S\d{1,2}E\d{1,2}|\d{1,2}x\d{2}|Season[\s._-]*\d+)(?:$|[\s._-])", re.IGNORECASE)
SKIP_SCAN_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".cache", ".Trash", "Trash"}


def clean_media_title(filename: str) -> str:
    """Turn a video filename like 'Dune.Part.Two.2024.1080p.mkv' into a clean display title."""
    stem = Path(filename).stem
    cleaned = re.sub(r"[._]+", " ", stem)
    # Strip common trailing release tags when preceded by space
    cleaned = re.sub(
        r"\b(2160p|1080p|720p|480p|4K|UHD|HDR|HDR10|x264|x265|H264|H265|HEVC|WEBRip|WEB-DL|BluRay|BRRip|DVDRip|AAC|DTS)\b.*$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_")
    return cleaned or stem


def classify_media_category(path: Path) -> str:
    """Classify a local video into 'tv' or 'movie' based on filename/parent folder."""
    check_str = f"{path.parent.name} {path.name}"
    if TV_EPISODE_RE.search(check_str):
        return "tv"
    lower_parts = {p.lower() for p in path.parts}
    if lower_parts & {"tv", "tv shows", "shows", "series", "anime", "episodes"}:
        return "tv"
    return "movie"


def get_suggested_media_folders() -> list[dict[str, str]]:
    """Suggest common user folders plus mounted external drives / Steam Deck SD cards."""
    suggestions: list[dict[str, str]] = []
    seen: set[str] = set()
    home = Path.home()

    candidates: list[tuple[str, Path]] = [
        ("Videos", home / "Videos"),
        ("Downloads", home / "Downloads"),
        ("Movies", home / "Movies"),
        ("Desktop", home / "Desktop"),
    ]
    # Detect mounted external drives / SD cards on Linux & macOS
    for mount_root in (Path("/run/media") / home.name, Path("/run/media"), Path("/media") / home.name, Path("/Volumes")):
        if mount_root.is_dir():
            try:
                for child in sorted(mount_root.iterdir()):
                    if child.is_dir() and not child.name.startswith("."):
                        candidates.append((f"Drive: {child.name}", child))
            except OSError:
                pass

    for label, p in candidates:
        try:
            if p.is_dir():
                resolved = str(p.resolve())
                if resolved not in seen:
                    seen.add(resolved)
                    suggestions.append({"label": label, "path": resolved})
        except OSError:
            continue
    return suggestions


def scan_media_library(max_depth: int = 6, max_items: int = 2000) -> dict[str, Any]:
    """Recursively scan all saved media folders and update the cached media catalog."""
    folders = STATE_STORE.get_media_folders()
    if not folders:
        default_dir = Path.home() / "Videos"
        if default_dir.is_dir():
            folders = STATE_STORE.add_media_folder(str(default_dir), "Videos")

    items: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    for folder_entry in folders:
        root_str = folder_entry.get("path", "")
        root_label = folder_entry.get("label") or Path(root_str).name or root_str
        root_path = Path(root_str)
        if not root_path.is_dir():
            continue

        base_depth = len(root_path.parts)
        for dirpath, dirnames, filenames in os.walk(root_path):
            cur = Path(dirpath)
            depth = len(cur.parts) - base_depth
            # Prune hidden/system folders and enforce max depth
            dirnames[:] = [
                d for d in sorted(dirnames)
                if not d.startswith(".") and d not in SKIP_SCAN_DIRS and depth < max_depth
            ]
            for fname in sorted(filenames):
                if fname.startswith("."):
                    continue
                fpath = cur / fname
                if fpath.suffix.lower() not in VIDEO_EXTENSIONS:
                    continue
                try:
                    resolved = str(fpath.resolve())
                    if resolved in seen_paths:
                        continue
                    seen_paths.add(resolved)
                    st = fpath.stat()
                    sub = find_sidecar_subtitle(fpath)
                    items.append(
                        {
                            "title": clean_media_title(fname),
                            "name": fname,
                            "path": resolved,
                            "folder_label": root_label,
                            "subfolder": cur.name if cur != root_path else "",
                            "category": classify_media_category(fpath),
                            "size_mb": round(st.st_size / (1024 * 1024), 1),
                            "mtime": int(st.st_mtime),
                            "ext": fpath.suffix.lower().lstrip("."),
                            "needs_remux": fpath.suffix.lower() not in DIRECT_ROKU_EXTENSIONS,
                            "subtitle": str(sub) if sub else "",
                        }
                    )
                    if len(items) >= max_items:
                        break
                except OSError:
                    continue
            if len(items) >= max_items:
                break

    items.sort(key=lambda x: x["title"].lower())
    STATE_STORE.set_media_library(items)
    return {
        "folders": folders,
        "suggested": get_suggested_media_folders(),
        "items": items,
        "scanned_count": len(items),
    }


# ---------------------------------------------------------------------------
# Web UI HTML
# ---------------------------------------------------------------------------

HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Universal LAN Stream Caster</title>
  <style>
    :root {
      --bg: #0f1117;
      --card: #181b24;
      --card2: #12151e;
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
      padding: 24px 16px 40px;
    }
    .container {
      width: 100%;
      max-width: 740px;
      display: flex;
      flex-direction: column;
      gap: 16px;
    }
    h1 { margin: 0; font-size: 1.55rem; }
    .subtitle { margin: 4px 0 0; color: var(--muted); font-size: 0.9rem; }
    .badges { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px; }
    .badge {
      font-size: 0.74rem;
      padding: 3px 8px;
      border-radius: 999px;
      border: 1px solid var(--border);
      background: var(--card);
      color: var(--muted);
    }
    .badge.ok { border-color: #245c3e; color: #8af0b4; background: #142a1f; }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 16px 18px;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }
    label {
      display: block;
      font-size: 0.83rem;
      color: var(--muted);
      margin-bottom: 5px;
      font-weight: 500;
    }
    input[type="text"], input[type="url"], select, textarea {
      width: 100%;
      padding: 9px 12px;
      border-radius: 9px;
      border: 1px solid var(--border);
      background: #10131a;
      color: var(--text);
      font-size: 0.92rem;
      outline: none;
      font-family: inherit;
    }
    textarea { min-height: 76px; resize: vertical; font-family: ui-monospace, monospace; font-size: 0.8rem; }
    input:focus, select:focus, textarea:focus { border-color: var(--accent); }
    .row { display: flex; gap: 10px; align-items: flex-end; flex-wrap: wrap; }
    .grow { flex: 1; min-width: 180px; }
    button {
      border: none;
      border-radius: 9px;
      padding: 9px 14px;
      font-size: 0.9rem;
      font-weight: 600;
      cursor: pointer;
      transition: background 0.15s, opacity 0.15s;
    }
    button:disabled { opacity: 0.55; cursor: not-allowed; }
    .btn-primary { background: var(--accent); color: #fff; }
    .btn-primary:hover:not(:disabled) { background: var(--accent-hover); }
    .btn-secondary { background: #262b38; color: var(--text); border: 1px solid var(--border); }
    .btn-secondary:hover:not(:disabled) { background: #313748; }
    .btn-sm { padding: 6px 10px; font-size: 0.8rem; }
    .tabs { display: flex; gap: 6px; border-bottom: 1px solid var(--border); padding-bottom: 10px; }
    .tab-btn {
      background: transparent;
      color: var(--muted);
      border: 1px solid transparent;
      padding: 7px 14px;
      border-radius: 8px;
    }
    .tab-btn.active { background: #262b38; color: var(--text); border-color: var(--border); }
    .tab-panel { display: none; flex-direction: column; gap: 12px; }
    .tab-panel.active { display: flex; }
    .checkbox-row {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 0.86rem;
      color: var(--muted);
      cursor: pointer;
      user-select: none;
      margin: 0;
    }
    .checkbox-row input { width: auto; accent-color: var(--accent); }
    .status {
      padding: 10px 12px;
      border-radius: 9px;
      font-size: 0.88rem;
      display: none;
      line-height: 1.4;
      word-break: break-word;
    }
    .status.show { display: block; }
    .status.info { background: #1c2438; border: 1px solid #30446e; color: #b7d0ff; }
    .status.ok { background: #142a1f; border: 1px solid #245c3e; color: #8af0b4; }
    .status.err { background: #2e161b; border: 1px solid #6e2835; color: #ff9aa5; }
    .now-playing { display: none; gap: 14px; align-items: flex-start; }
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
    .meta-title { font-weight: 600; font-size: 0.96rem; margin-bottom: 4px; }
    .meta-sub { font-size: 0.8rem; color: var(--muted); margin-bottom: 6px; }
    .stream-url {
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 0.75rem;
      color: #a9b4c9;
      background: #10131a;
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 6px 8px;
      overflow-x: auto;
      white-space: nowrap;
    }
    .list-box {
      max-height: 290px;
      overflow-y: auto;
      border: 1px solid var(--border);
      border-radius: 9px;
      background: var(--card2);
      display: flex;
      flex-direction: column;
    }
    .list-item {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding: 8px 12px;
      border-bottom: 1px solid #1f2431;
      font-size: 0.86rem;
    }
    .list-item:last-child { border-bottom: none; }
    .list-item-main { min-width: 0; flex: 1; }
    .list-item-title { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-weight: 500; }
    .list-item-sub { font-size: 0.76rem; color: var(--muted); }
    .remote-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(92px, 1fr));
      gap: 8px;
    }
    .hint { font-size: 0.79rem; color: var(--muted); line-height: 1.45; }
    .btn-group { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
    .pin-overlay {
      position: fixed; inset: 0; background: rgba(10,12,18,0.92);
      display: none; align-items: center; justify-content: center; z-index: 999; padding: 16px;
    }
    .pin-overlay.show { display: flex; }
    .pin-box {
      background: var(--card); border: 1px solid var(--border); border-radius: 14px;
      padding: 20px; width: 100%; max-width: 320px; display: flex; flex-direction: column; gap: 12px;
    }
    .qr-wrap { display: flex; gap: 16px; align-items: center; flex-wrap: wrap; }
    .qr-img { width: 148px; height: 148px; border-radius: 10px; border: 1px solid var(--border); background: #10131a; }
    .encoder-bar {
      display: none; align-items: center; justify-content: space-between; gap: 10px;
      padding: 8px 12px; border-radius: 9px; background: #1c2438; border: 1px solid #30446e;
      font-size: 0.83rem; color: #b7d0ff;
    }
    .encoder-bar.show { display: flex; }
    .pill-row { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
    .pill-btn {
      background: #1b2030; color: var(--muted); border: 1px solid var(--border);
      border-radius: 999px; padding: 5px 11px; font-size: 0.78rem; font-weight: 600;
    }
    .pill-btn.active { background: var(--accent); color: #fff; border-color: var(--accent); }
    .pill-btn:hover:not(.active) { background: #262c3f; color: var(--text); }
    .subpanel { display: none; flex-direction: column; gap: 10px; }
    .subpanel.active { display: flex; }
  </style>
</head>
<body>
  <div id="pinOverlay" class="pin-overlay">
    <div class="pin-box">
      <h2 style="margin:0;font-size:1.1rem">Enter Phone Remote PIN</h2>
      <div class="hint">Enter the 4-digit PIN shown on the host computer to unlock remote control.</div>
      <input id="pinInput" type="password" inputmode="numeric" maxlength="12" placeholder="4-digit PIN" />
      <button id="pinSubmitBtn" class="btn-primary" type="button">Unlock</button>
      <div id="pinErr" class="hint" style="color:#ff9aa5"></div>
    </div>
  </div>
  <div id="firefoxModal" class="pin-overlay">
    <div class="pin-box" style="max-width:460px">
      <h2 style="margin:0;font-size:1.1rem">Add Firefox Plugin</h2>
      <div class="hint">Install the companion Firefox extension to detect &amp; cast .m3u8 / .mp4 streams from any browser tab.</div>
      <div class="btn-row">
        <a id="downloadFirefoxXpiBtn" class="btn-primary" href="/api/firefox-plugin/download" download="universal-lan-stream-caster-firefox.xpi" style="text-decoration:none;text-align:center">Download .xpi Package</a>
        <button id="copyFirefoxDebugBtn" class="btn-secondary" type="button">Copy about:debugging URL</button>
      </div>
      <div class="hint" style="line-height:1.45">
        <strong>Standard Firefox:</strong> Open <code>about:debugging#/runtime/this-firefox</code>, click <strong>Load Temporary Add-on…</strong>, and select either the downloaded <code>.xpi</code> or:
      </div>
      <div class="row" style="gap:6px">
        <input id="firefoxManifestPathInput" type="text" readonly class="grow" style="font-family:monospace;font-size:0.78rem" />
        <button id="copyFirefoxPathBtn" class="btn-secondary" type="button">Copy Path</button>
      </div>
      <div class="hint"><strong>Firefox Developer Edition / Nightly / LibreWolf:</strong> With <code>xpinstall.signatures.required</code> set to <code>false</code>, clicking <strong>Download .xpi Package</strong> installs it permanently.</div>
      <div class="btn-row" style="justify-content:flex-end">
        <button id="closeFirefoxModalBtn" class="btn-secondary" type="button">Close</button>
      </div>
    </div>
  </div>
  <div class="container">
    <div>
      <h1>Universal LAN Stream Caster</h1>
      <p class="subtitle">Cast web videos, live streams, browser tabs, local files, and IPTV playlists to Roku, Chromecast, Apple TV, or Fire TV Stick.</p>
      <div id="capBadges" class="badges"></div>
    </div>

    <div class="card">
      <div class="tabs" id="deviceTabs">
        <button class="tab-btn active" type="button" data-device="roku">Roku</button>
        <button class="tab-btn" type="button" data-device="chromecast">Chromecast</button>
        <button class="tab-btn" type="button" data-device="appletv">Apple TV</button>
        <button class="tab-btn" type="button" data-device="firetv">Fire TV Stick</button>
      </div>

      <div class="row">
        <div class="grow">
          <label id="deviceSelectLabel" for="rokuSelect">Discovered Roku Devices</label>
          <select id="rokuSelect">
            <option value="">Click "Scan Network" or enter IP manually</option>
          </select>
        </div>
        <button id="scanBtn" class="btn-secondary" type="button">Scan Network</button>
      </div>

      <div class="row">
        <div class="grow">
          <label id="deviceIpLabel" for="rokuIp">Roku IP Address</label>
          <input id="rokuIp" type="text" placeholder="e.g. 192.168.1.42" autocomplete="off" />
        </div>
        <div id="firetvModeWrap" class="grow" style="display:none">
          <label for="firetvMode">Fire TV Connection Mode</label>
          <select id="firetvMode">
            <option value="adb">ADB over Wi-Fi (opens in VLC / Kodi)</option>
            <option value="dlna">DLNA / UPnP Receiver (Kodi / AirScreen)</option>
          </select>
        </div>
      </div>
      <div id="deviceHint" class="hint"></div>
    </div>

    <div class="card">
      <div class="tabs">
        <button class="tab-btn active" type="button" data-tab="web">Web URL / Live</button>
        <button class="tab-btn" type="button" data-tab="capture">Cast Tab / Screen</button>
        <button class="tab-btn" type="button" data-tab="local">Local Files</button>
        <button class="tab-btn" type="button" data-tab="iptv">IPTV / M3U</button>
        <button class="tab-btn" type="button" data-tab="queue">Queue / History</button>
        <button class="tab-btn" type="button" data-tab="phone">Phone Remote</button>
      </div>

      <!-- TAB 1: WEB URL -->
      <div id="tab-web" class="tab-panel active">
        <div>
          <label for="videoUrl">Website, Live Stream, or Direct Media URL</label>
          <input id="videoUrl" type="url" placeholder="https://..." autocomplete="off" />
        </div>

        <div class="row">
          <div class="grow">
            <label for="extractorMode">Source Extractor</label>
            <select id="extractorMode">
              <option value="auto">Auto (yt-dlp &rarr; Streamlink fallback)</option>
              <option value="ytdlp">yt-dlp (YouTube, Vimeo, Archive.org, 1000+ sites)</option>
              <option value="streamlink">Streamlink (Live streams: Twitch, Kick, public TV)</option>
              <option value="playwright">Browser Sniffer (Playwright — optional)</option>
              <option value="direct">Direct Stream URL (skip extractor: .mp4 / .m3u8)</option>
            </select>
          </div>
          <div class="grow">
            <label for="qualityMode">Format Preference</label>
            <select id="qualityMode">
              <option value="auto">Auto (Best MP4 or HLS)</option>
              <option value="mp4">Prefer Direct MP4</option>
              <option value="hls">Prefer HLS (.m3u8)</option>
            </select>
          </div>
        </div>

        <div id="formatPickerWrap" style="display:none">
          <label for="formatIdSelect">Specific Video Quality / Resolution</label>
          <select id="formatIdSelect">
            <option value="">Auto (Best Compatible)</option>
          </select>
        </div>

        <label class="checkbox-row">
          <input id="nativeApp" type="checkbox" checked />
          <span>Launch native Roku app when available (YouTube, Vimeo, Tubi)</span>
        </label>
        <label class="checkbox-row">
          <input id="forceRemux" type="checkbox" />
          <span>Remux through ffmpeg to local HLS (fixes split audio/video or unsupported containers)</span>
        </label>
        <label class="checkbox-row">
          <input id="useHwEncode" type="checkbox" />
          <span id="hwEncodeLabel">Use GPU hardware encoding when transcoding (auto-fallback to CPU)</span>
        </label>
        <label class="checkbox-row">
          <input id="useProxy" type="checkbox" />
          <span>Proxy stream through this computer (forwards Referer / User-Agent headers)</span>
        </label>

        <div id="refererWrap" style="display:none">
          <label for="customReferer">Optional Referer Header</label>
          <input id="customReferer" type="url" placeholder="https://example.com/" autocomplete="off" />
        </div>

        <div class="row">
          <button id="castBtn" class="btn-primary" type="button">Extract &amp; Cast to Roku</button>
          <button id="extractBtn" class="btn-secondary" type="button">Extract Only</button>
          <button id="formatsBtn" class="btn-secondary" type="button">Load Qualities</button>
          <button id="webQueueBtn" class="btn-secondary" type="button">+ Queue</button>
          <button id="webFavBtn" class="btn-secondary" type="button">&#9733; Favorite</button>
        </div>
      </div>

      <!-- TAB 2: LIVE BROWSER TAB / SCREEN CAPTURE -->
      <div id="tab-capture" class="tab-panel">
        <div class="hint">
          Cast <strong>any browser tab or screen</strong> directly to your Roku (works on any non-DRM web video player).
          When prompted by your browser, pick the tab you want to cast and make sure <strong>"Also share tab audio"</strong> is checked.
        </div>
        <div class="row">
          <div class="grow">
            <label for="captureQuality">Capture Resolution</label>
            <select id="captureQuality">
              <option value="720">720p @ 30fps (Recommended — smooth &amp; low CPU)</option>
              <option value="1080">1080p @ 30fps (Higher CPU usage)</option>
            </select>
          </div>
        </div>
        <div class="row">
          <button id="captureStartBtn" class="btn-primary" type="button">Start Casting Tab / Screen</button>
          <button id="captureStopBtn" class="btn-secondary" type="button" disabled>Stop Casting</button>
        </div>
        <div class="hint">
          Note: Expect ~5–8 seconds of HLS buffer delay on the Roku. For native 1080p/4K quality with zero re-encoding, install the companion Chrome/Chromium extension from the <code>extension/</code> folder.
        </div>
      </div>

      <!-- TAB 3: LOCAL MEDIA LIBRARY, SCANNER & BROWSER -->
      <div id="tab-local" class="tab-panel">
        <div class="row" style="justify-content:space-between;align-items:center">
          <div class="pill-row" id="localSubTabs">
            <button class="pill-btn active" type="button" data-localview="library">Media Library (<span id="libCount">0</span>)</button>
            <button class="pill-btn" type="button" data-localview="folders">Scan Folders</button>
            <button class="pill-btn" type="button" data-localview="browse">Folder Browser</button>
          </div>
          <button id="scanLibraryBtn" class="btn-primary btn-sm" type="button">Scan Media</button>
        </div>

        <label class="checkbox-row">
          <input id="localForceRemux" type="checkbox" />
          <span>Force ffmpeg HLS remux (MKV/WebM/AVI are remuxed automatically)</span>
        </label>
        <label class="checkbox-row">
          <input id="localSubtitles" type="checkbox" checked />
          <span>Auto-load matching .srt / .vtt subtitles (native on Chromecast, burned-in on Roku/Apple TV/Fire TV)</span>
        </label>

        <!-- SUBVIEW A: MEDIA LIBRARY MENU -->
        <div id="localview-library" class="subpanel active">
          <div class="pill-row" id="libCategoryPills">
            <button class="pill-btn active" type="button" data-cat="all">All</button>
            <button class="pill-btn" type="button" data-cat="movie">Movies</button>
            <button class="pill-btn" type="button" data-cat="tv">TV Shows</button>
            <button class="pill-btn" type="button" data-cat="recent">Recent</button>
            <button class="pill-btn" type="button" data-cat="subtitles">With Subtitles</button>
          </div>
          <div class="row">
            <div class="grow">
              <input id="libSearchInput" type="text" placeholder="Search your local media library..." />
            </div>
            <select id="libFolderFilter" style="width:150px">
              <option value="">All Folders</option>
            </select>
            <select id="libSortSelect" style="width:135px">
              <option value="title">Name A–Z</option>
              <option value="newest">Newest First</option>
              <option value="largest">Largest First</option>
            </select>
          </div>
          <div id="libraryList" class="list-box">
            <div class="list-item"><span class="list-item-sub">Click "Scan Media" or add folders in "Scan Folders" to build your library.</span></div>
          </div>
        </div>

        <!-- SUBVIEW B: MANAGE SCAN FOLDERS -->
        <div id="localview-folders" class="subpanel">
          <div>
            <label>Quick-Add Common Folders &amp; External Drives / SD Cards</label>
            <div id="suggestedFoldersRow" class="pill-row"></div>
          </div>
          <div class="row">
            <div class="grow">
              <label for="addMediaFolderInput">Add Custom Media Folder Path</label>
              <input id="addMediaFolderInput" type="text" placeholder="/home/deck/Videos or /run/media/..." />
            </div>
            <button id="addMediaFolderBtn" class="btn-secondary" type="button">Add Folder</button>
          </div>
          <label style="margin:2px 0 0">Saved Scan Folders</label>
          <div id="savedFoldersList" class="list-box">
            <div class="list-item"><span class="list-item-sub">No folders added yet. Click a quick-add folder above or enter a path.</span></div>
          </div>
        </div>

        <!-- SUBVIEW C: FOLDER BROWSER -->
        <div id="localview-browse" class="subpanel">
          <div class="row">
            <div class="grow">
              <label for="localDirInput">Folder on This Computer</label>
              <input id="localDirInput" type="text" placeholder="/home/deck/Videos" />
            </div>
            <button id="localLoadBtn" class="btn-secondary" type="button">Open</button>
            <button id="addCurrentDirBtn" class="btn-primary" type="button">+ Add to Library</button>
          </div>
          <div id="localList" class="list-box">
            <div class="list-item"><span class="list-item-sub">Loading folder...</span></div>
          </div>
        </div>
      </div>

      <!-- TAB 3: IPTV / M3U -->
      <div id="tab-iptv" class="tab-panel">
        <div class="row">
          <div class="grow">
            <label for="m3uUrlInput">M3U / M3U8 Playlist URL</label>
            <input id="m3uUrlInput" type="url" placeholder="https://iptv-org.github.io/iptv/index.m3u" />
          </div>
          <button id="m3uLoadBtn" class="btn-primary" type="button">Load Playlist</button>
        </div>
        <div>
          <label for="m3uRawInput">Or Paste Raw M3U Content</label>
          <textarea id="m3uRawInput" placeholder="#EXTM3U&#10;#EXTINF:-1,Example Channel&#10;https://example.com/live.m3u8"></textarea>
        </div>
        <div class="row">
          <div class="grow">
            <input id="m3uFilter" type="text" placeholder="Search channels by name or group..." />
          </div>
          <button id="m3uParseRawBtn" class="btn-secondary" type="button">Parse Pasted M3U</button>
        </div>
        <div id="m3uList" class="list-box">
          <div class="list-item"><span class="list-item-sub">Load an M3U playlist URL or paste M3U text above.</span></div>
        </div>
      </div>

      <!-- TAB 5: QUEUE, FAVORITES & HISTORY -->
      <div id="tab-queue" class="tab-panel">
        <div class="row" style="justify-content:space-between;align-items:center">
          <label style="margin:0">Up Next Queue</label>
          <div class="btn-group">
            <button id="playNextBtn" class="btn-primary btn-sm" type="button">Play Next</button>
            <button id="clearQueueBtn" class="btn-secondary btn-sm" type="button">Clear Queue</button>
          </div>
        </div>
        <div id="queueList" class="list-box"></div>

        <label style="margin:4px 0 0">Favorites</label>
        <div id="favList" class="list-box"></div>

        <div class="row" style="justify-content:space-between;align-items:center">
          <label style="margin:0">Recent History</label>
          <button id="clearHistoryBtn" class="btn-secondary btn-sm" type="button">Clear History</button>
        </div>
        <div id="historyList" class="list-box"></div>
      </div>

      <!-- TAB 6: PHONE REMOTE (QR CODE + PIN) -->
      <div id="tab-phone" class="tab-panel">
        <div class="qr-wrap">
          <img id="qrImg" class="qr-img" alt="Phone Remote QR Code" style="display:none" />
          <div class="grow" style="display:flex;flex-direction:column;gap:8px">
            <div style="font-weight:600">Control from Your Phone on the Couch</div>
            <div id="phoneUrlText" class="stream-url"></div>
            <div id="phonePinText" class="hint"></div>
            <div id="phoneHintText" class="hint"></div>
          </div>
        </div>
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
      <div id="encoderBar" class="encoder-bar">
        <span id="encoderText">ffmpeg active</span>
        <button id="stopStreamBtn" class="btn-secondary btn-sm" type="button">Stop Stream</button>
      </div>
      <label id="remoteLabel" style="margin:0">Roku Playback Controls</label>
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
    </div>
    <div class="card">
      <label style="margin:0">Companion Plugins &amp; Extensions</label>
      <div class="hint">Install plugins to cast directly from VLC Media Player or Firefox browser tabs.</div>
      <div class="btn-row">
        <button id="installVlcPluginBtn" class="btn-secondary" type="button" title="Install the Universal LAN Stream Caster extension into VLC Media Player">+ Add VLC Plugin</button>
        <button id="addFirefoxPluginBtn" class="btn-secondary" type="button" title="Install the Universal LAN Stream Caster extension in Firefox">+ Add Firefox Plugin</button>
      </div>
      <div id="pluginStatus" class="hint" style="display:none"></div>
    </div>
    <div class="hint" style="text-align:center;opacity:0.75;padding:4px 8px;border-top:1px solid var(--border);margin-top:4px">
      <strong>Disclaimer:</strong> Provided "as is" for personal, lawful LAN use. The author is not responsible or liable for what you choose to play, stream, or cast, nor for where any video or media stream is hosted. You are solely responsible for complying with applicable laws and terms of service.
    </div>
    <div class="hint" id="versionFooter" style="text-align:center;opacity:0.75">Universal LAN Stream Caster</div>
  </div>

  <script>
    const rokuSelect = document.getElementById('rokuSelect');
    const rokuIpInput = document.getElementById('rokuIp');
    const deviceSelectLabel = document.getElementById('deviceSelectLabel');
    const deviceIpLabel = document.getElementById('deviceIpLabel');
    const firetvModeWrap = document.getElementById('firetvModeWrap');
    const firetvModeSelect = document.getElementById('firetvMode');
    const deviceHint = document.getElementById('deviceHint');
    const remoteLabel = document.getElementById('remoteLabel');

    const DEVICE_META = {
      roku: {
        label: 'Roku',
        hint: 'Tip: YouTube/Vimeo/Tubi launch natively. For Cast Tab, Local Files, or IPTV on Roku OS 14–16, enable Settings → Apple AirPlay and HomeKit → AirPlay: On (Require Code: Off).',
      },
      chromecast: {
        label: 'Chromecast',
        hint: 'Tip: Works with Chromecast, Google TV, and Android TV devices on your local network (port 8009).',
      },
      appletv: {
        label: 'Apple TV',
        hint: 'Tip: On Apple TV, set Settings → AirPlay and HomeKit → Allow Access → "Anyone on the Same Network" for passwordless casting.',
      },
      firetv: {
        label: 'Fire TV Stick',
        hint: 'Tip: For ADB mode, enable Developer Options → ADB Debugging on Fire TV and install VLC or Kodi. For DLNA mode, open Kodi or AirScreen first.',
      },
    };
    let activeDevice = localStorage.getItem('caster_active_device') || 'roku';
    if (!DEVICE_META[activeDevice]) activeDevice = 'roku';
    const videoUrlInput = document.getElementById('videoUrl');
    const extractorModeSelect = document.getElementById('extractorMode');
    const qualityModeSelect = document.getElementById('qualityMode');
    const formatPickerWrap = document.getElementById('formatPickerWrap');
    const formatIdSelect = document.getElementById('formatIdSelect');
    const formatsBtn = document.getElementById('formatsBtn');
    const webQueueBtn = document.getElementById('webQueueBtn');
    const webFavBtn = document.getElementById('webFavBtn');
    const nativeAppCheckbox = document.getElementById('nativeApp');
    const forceRemuxCheckbox = document.getElementById('forceRemux');
    const useHwEncodeCheckbox = document.getElementById('useHwEncode');
    const hwEncodeLabel = document.getElementById('hwEncodeLabel');
    const useProxyCheckbox = document.getElementById('useProxy');
    const localSubtitles = document.getElementById('localSubtitles');
    const encoderBar = document.getElementById('encoderBar');
    const encoderText = document.getElementById('encoderText');
    const stopStreamBtn = document.getElementById('stopStreamBtn');
    const queueList = document.getElementById('queueList');
    const favList = document.getElementById('favList');
    const historyList = document.getElementById('historyList');
    const playNextBtn = document.getElementById('playNextBtn');
    const clearQueueBtn = document.getElementById('clearQueueBtn');
    const clearHistoryBtn = document.getElementById('clearHistoryBtn');
    const qrImg = document.getElementById('qrImg');
    const phoneUrlText = document.getElementById('phoneUrlText');
    const phonePinText = document.getElementById('phonePinText');
    const phoneHintText = document.getElementById('phoneHintText');
    const pinOverlay = document.getElementById('pinOverlay');
    const pinInput = document.getElementById('pinInput');
    const pinSubmitBtn = document.getElementById('pinSubmitBtn');
    const pinErr = document.getElementById('pinErr');
    const refererWrap = document.getElementById('refererWrap');
    const customRefererInput = document.getElementById('customReferer');
    const scanBtn = document.getElementById('scanBtn');
    const castBtn = document.getElementById('castBtn');
    const extractBtn = document.getElementById('extractBtn');
    const statusBox = document.getElementById('statusBox');
    const nowPlaying = document.getElementById('nowPlaying');
    const thumbImg = document.getElementById('thumbImg');
    const metaTitle = document.getElementById('metaTitle');
    const metaSub = document.getElementById('metaSub');
    const streamUrlBox = document.getElementById('streamUrlBox');
    const capBadges = document.getElementById('capBadges');

    // Live tab/screen capture elements
    const captureQuality = document.getElementById('captureQuality');
    const captureStartBtn = document.getElementById('captureStartBtn');
    const captureStopBtn = document.getElementById('captureStopBtn');
    let captureStream = null;
    let captureRecorder = null;
    let captureJobId = null;
    let captureCastSent = false;
    let captureUploadChain = Promise.resolve();

    // Local files & library elements
    const localDirInput = document.getElementById('localDirInput');
    const localLoadBtn = document.getElementById('localLoadBtn');
    const addCurrentDirBtn = document.getElementById('addCurrentDirBtn');
    const localForceRemux = document.getElementById('localForceRemux');
    const localList = document.getElementById('localList');
    const scanLibraryBtn = document.getElementById('scanLibraryBtn');
    const libCount = document.getElementById('libCount');
    const libSearchInput = document.getElementById('libSearchInput');
    const libFolderFilter = document.getElementById('libFolderFilter');
    const libSortSelect = document.getElementById('libSortSelect');
    const libraryList = document.getElementById('libraryList');
    const suggestedFoldersRow = document.getElementById('suggestedFoldersRow');
    const addMediaFolderInput = document.getElementById('addMediaFolderInput');
    const addMediaFolderBtn = document.getElementById('addMediaFolderBtn');
    const savedFoldersList = document.getElementById('savedFoldersList');
    let localLoadedOnce = false;
    let libraryData = { folders: [], suggested: [], items: [] };
    let activeLibCategory = 'all';

    // IPTV elements
    const m3uUrlInput = document.getElementById('m3uUrlInput');
    const m3uLoadBtn = document.getElementById('m3uLoadBtn');
    const m3uRawInput = document.getElementById('m3uRawInput');
    const m3uParseRawBtn = document.getElementById('m3uParseRawBtn');
    const m3uFilter = document.getElementById('m3uFilter');
    const m3uList = document.getElementById('m3uList');
    let m3uChannels = [];

    function getTargetPayload() {
      return {
        device_type: activeDevice,
        target_ip: rokuIpInput.value.trim(),
        roku_ip: rokuIpInput.value.trim(),
        firetv_mode: firetvModeSelect.value,
      };
    }

    function applyDeviceTab(device, doScan = false) {
      activeDevice = device;
      localStorage.setItem('caster_active_device', device);
      const meta = DEVICE_META[device];

      document.querySelectorAll('#deviceTabs [data-device]').forEach((b) => {
        b.classList.toggle('active', b.dataset.device === device);
      });
      deviceSelectLabel.textContent = `Discovered ${meta.label} Devices`;
      deviceIpLabel.textContent = `${meta.label} IP Address`;
      castBtn.textContent = `Extract & Cast to ${meta.label}`;
      remoteLabel.textContent = `${meta.label} Playback Controls`;
      deviceHint.textContent = meta.hint;
      firetvModeWrap.style.display = device === 'firetv' ? 'block' : 'none';
      nativeAppCheckbox.closest('label').style.display = device === 'roku' ? 'flex' : 'none';

      const saved = localStorage.getItem('caster_ip_' + device) || (device === 'roku' ? localStorage.getItem('roku_caster_ip') : '') || '';
      rokuIpInput.value = saved;
      rokuSelect.innerHTML = `<option value="">Click "Scan Network" or enter ${meta.label} IP manually</option>`;
      if (doScan) scanRokus();
    }

    document.querySelectorAll('#deviceTabs [data-device]').forEach((btn) => {
      btn.addEventListener('click', () => applyDeviceTab(btn.dataset.device, true));
    });

    rokuIpInput.addEventListener('change', () => {
      localStorage.setItem('caster_ip_' + activeDevice, rokuIpInput.value.trim());
    });
    rokuSelect.addEventListener('change', () => {
      if (rokuSelect.value) {
        rokuIpInput.value = rokuSelect.value;
        localStorage.setItem('caster_ip_' + activeDevice, rokuSelect.value);
        const opt = rokuSelect.options[rokuSelect.selectedIndex];
        if (activeDevice === 'firetv' && opt && opt.dataset.mode) {
          firetvModeSelect.value = opt.dataset.mode;
        }
      }
    });

    function updateRefererVisibility() {
      refererWrap.style.display = (extractorModeSelect.value === 'direct' || useProxyCheckbox.checked) ? 'block' : 'none';
    }
    extractorModeSelect.addEventListener('change', updateRefererVisibility);
    useProxyCheckbox.addEventListener('change', updateRefererVisibility);

    // Source Tabs
    document.querySelectorAll('.tab-btn[data-tab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('.tab-btn[data-tab]').forEach((b) => b.classList.remove('active'));
        document.querySelectorAll('.tab-panel').forEach((p) => p.classList.remove('active'));
        btn.classList.add('active');
        document.getElementById('tab-' + btn.dataset.tab).classList.add('active');
        if (btn.dataset.tab === 'local' && !localLoadedOnce) {
          localLoadedOnce = true;
          loadLibrary();
          loadLocalDir('');
        }
        if (btn.dataset.tab === 'queue') loadState();
        if (btn.dataset.tab === 'phone') loadPhoneRemote();
      });
    });

    function setStatus(msg, kind = 'info') {
      statusBox.textContent = msg;
      statusBox.className = 'status show ' + kind;
    }

    function showMediaInfo(data) {
      metaTitle.textContent = data.title || 'Untitled Video';
      const parts = [];
      if (data.source) parts.push('Source: ' + data.source);
      if (data.video_format) parts.push('Format: ' + data.video_format.toUpperCase());
      if (data.resolution) parts.push(data.resolution);
      if (data.remuxed) parts.push('ffmpeg HLS');
      if (data.proxied) parts.push('Proxied');
      metaSub.textContent = parts.join(' • ');
      streamUrlBox.textContent = data.cast_url || data.stream_url || '';
      if (data.thumbnail && (data.thumbnail.startsWith('http://') || data.thumbnail.startsWith('https://'))) {
        thumbImg.src = data.thumbnail;
        thumbImg.style.display = 'block';
      } else {
        thumbImg.style.display = 'none';
      }
      nowPlaying.classList.add('show');
    }

    async function loadCapabilities() {
      try {
        const res = await fetch('/api/capabilities');
        if (res.status === 401) {
          pinOverlay.classList.add('show');
          return;
        }
        const caps = await res.json();
        const vf = document.getElementById('versionFooter');
        if (vf && caps.version) {
          vf.textContent = `Universal LAN Stream Caster v${caps.version} (Build ${caps.build || ''})`;
        }
        if (caps.hw_encoder && caps.hw_encoder !== 'libx264') {
          hwEncodeLabel.textContent = `Use GPU hardware encoding (${caps.hw_encoder} detected — auto-fallback to CPU)`;
        }
        const items = [
          ['yt-dlp', caps.yt_dlp],
          ['Streamlink', caps.streamlink],
          ['ffmpeg', caps.ffmpeg],
          ['GPU: ' + (caps.hw_encoder || 'CPU'), caps.hw_encoder && caps.hw_encoder !== 'libx264'],
          ['Chromecast', caps.chromecast],
          ['Apple TV', caps.appletv],
          ['Fire TV ADB', caps.firetv_adb],
          ['Playwright (optional)', caps.playwright],
        ];
        capBadges.innerHTML = items.map(([label, ok]) =>
          `<span class="badge ${ok ? 'ok' : ''}">${label} ${ok ? '✓' : '—'}</span>`
        ).join('');
        const vlcBtn = document.getElementById('installVlcPluginBtn');
        if (vlcBtn) {
          if (caps.vlc_plugin_installed) {
            vlcBtn.textContent = 'VLC Plugin ✓ (Reinstall)';
            vlcBtn.classList.add('active');
          } else {
            vlcBtn.textContent = '+ Add VLC Plugin';
            vlcBtn.classList.remove('active');
          }
        }
        const ffPathInput = document.getElementById('firefoxManifestPathInput');
        if (ffPathInput && caps.firefox_manifest_path) {
          ffPathInput.value = caps.firefox_manifest_path;
        }
      } catch {}
    }

    const firefoxModal = document.getElementById('firefoxModal');
    const addFirefoxPluginBtn = document.getElementById('addFirefoxPluginBtn');
    const closeFirefoxModalBtn = document.getElementById('closeFirefoxModalBtn');
    const copyFirefoxDebugBtn = document.getElementById('copyFirefoxDebugBtn');
    const copyFirefoxPathBtn = document.getElementById('copyFirefoxPathBtn');
    const firefoxManifestPathInput = document.getElementById('firefoxManifestPathInput');

    if (addFirefoxPluginBtn && firefoxModal) {
      addFirefoxPluginBtn.addEventListener('click', () => {
        firefoxModal.classList.add('show');
      });
    }
    if (closeFirefoxModalBtn && firefoxModal) {
      closeFirefoxModalBtn.addEventListener('click', () => {
        firefoxModal.classList.remove('show');
      });
    }
    if (firefoxModal) {
      firefoxModal.addEventListener('click', (e) => {
        if (e.target === firefoxModal) firefoxModal.classList.remove('show');
      });
    }
    if (copyFirefoxDebugBtn) {
      copyFirefoxDebugBtn.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText('about:debugging#/runtime/this-firefox');
          copyFirefoxDebugBtn.textContent = 'Copied ✓';
          setTimeout(() => { copyFirefoxDebugBtn.textContent = 'Copy about:debugging URL'; }, 1800);
        } catch {}
      });
    }
    if (copyFirefoxPathBtn && firefoxManifestPathInput) {
      copyFirefoxPathBtn.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(firefoxManifestPathInput.value);
          copyFirefoxPathBtn.textContent = 'Copied ✓';
          setTimeout(() => { copyFirefoxPathBtn.textContent = 'Copy Path'; }, 1800);
        } catch {}
      });
    }

    const installVlcPluginBtn = document.getElementById('installVlcPluginBtn');
    const pluginStatus = document.getElementById('pluginStatus');
    if (installVlcPluginBtn) {
      installVlcPluginBtn.addEventListener('click', async () => {
        installVlcPluginBtn.disabled = true;
        installVlcPluginBtn.textContent = 'Installing VLC Plugin...';
        try {
          const res = await fetch('/api/vlc-plugin/install', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: '{}',
          });
          const data = await res.json();
          if (!res.ok) throw new Error(data.error || 'VLC plugin install failed');
          installVlcPluginBtn.textContent = 'VLC Plugin ✓ (Reinstall)';
          installVlcPluginBtn.classList.add('active');
          const paths = (data.installed_paths || []).join(', ');
          const msg = `${data.message}${paths ? ' (' + paths + ')' : ''}`;
          setStatus(msg, 'ok');
          if (pluginStatus) {
            pluginStatus.style.display = 'block';
            pluginStatus.style.color = '#7ee2a8';
            pluginStatus.textContent = msg;
          }
        } catch (err) {
          installVlcPluginBtn.textContent = '+ Add VLC Plugin';
          const errMsg = err.message || 'Could not install VLC plugin.';
          setStatus(errMsg, 'err');
          if (pluginStatus) {
            pluginStatus.style.display = 'block';
            pluginStatus.style.color = '#ff9aa5';
            pluginStatus.textContent = errMsg;
          }
        } finally {
          installVlcPluginBtn.disabled = false;
        }
      });
    }

    async function scanRokus() {
      const label = DEVICE_META[activeDevice].label;
      scanBtn.disabled = true;
      scanBtn.textContent = 'Scanning...';
      setStatus(`Scanning local network for ${label} devices...`, 'info');
      try {
        const res = await fetch('/api/discover?device=' + encodeURIComponent(activeDevice));
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Discovery failed');
        rokuSelect.innerHTML = '';
        if (!data.devices.length) {
          rokuSelect.innerHTML = `<option value="">No ${label} devices found (enter IP manually)</option>`;
          setStatus(`No ${label} devices found automatically. You can still enter its IP manually.`, 'info');
        } else {
          for (const d of data.devices) {
            const opt = document.createElement('option');
            opt.value = d.ip;
            if (d.mode) opt.dataset.mode = d.mode;
            opt.textContent = d.model ? `${d.name} (${d.model} - ${d.ip})` : `${d.name} (${d.ip})`;
            rokuSelect.appendChild(opt);
          }
          if (!rokuIpInput.value.trim()) {
            rokuIpInput.value = data.devices[0].ip;
            localStorage.setItem('caster_ip_' + activeDevice, data.devices[0].ip);
            if (activeDevice === 'firetv' && data.devices[0].mode) {
              firetvModeSelect.value = data.devices[0].mode;
            }
          }
          setStatus(`Found ${data.devices.length} ${label} device(s).`, 'ok');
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
      const target = getTargetPayload();
      const label = DEVICE_META[activeDevice].label;
      if (!url) return setStatus('Please paste a website or video URL first.', 'err');
      if (doCast && !target.target_ip) return setStatus(`Please scan for a ${label} or enter its IP address.`, 'err');

      castBtn.disabled = true;
      extractBtn.disabled = true;
      setStatus(doCast ? `Extracting stream and casting to ${label}...` : 'Extracting stream...', 'info');

      try {
        const res = await fetch(doCast ? '/api/cast' : '/api/extract', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            ...target,
            url,
            extractor_mode: extractorModeSelect.value,
            quality_mode: qualityModeSelect.value,
            format_id: formatIdSelect.value,
            native_app: activeDevice === 'roku' && nativeAppCheckbox.checked,
            force_remux: forceRemuxCheckbox.checked,
            use_hw_encode: useHwEncodeCheckbox.checked,
            use_proxy: useProxyCheckbox.checked,
            referer: customRefererInput.value.trim(),
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Request failed');

        showMediaInfo(data);
        if (doCast) {
          localStorage.setItem('caster_ip_' + activeDevice, target.target_ip);
          setStatus(`Casting "${data.title}" to ${label} (${target.target_ip})!`, 'ok');
        } else {
          setStatus(`Extracted stream for "${data.title}".`, 'ok');
        }
      } catch (err) {
        setStatus(err.message, 'err');
      } finally {
        castBtn.disabled = false;
        extractBtn.disabled = false;
      }
    }

    // Local Files
    async function loadLocalDir(dirPath) {
      localList.innerHTML = '<div class="list-item"><span class="list-item-sub">Loading...</span></div>';
      try {
        const qs = dirPath ? '?dir=' + encodeURIComponent(dirPath) : '';
        const res = await fetch('/api/local/list' + qs);
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Could not open folder');
        localDirInput.value = data.dir;
        localList.innerHTML = '';

        function makeListRow(titleText, subText, btnText, btnClass, onClick) {
          const row = document.createElement('div');
          row.className = 'list-item';
          const main = document.createElement('div');
          main.className = 'list-item-main';
          const titleEl = document.createElement('div');
          titleEl.className = 'list-item-title';
          titleEl.textContent = titleText;
          main.appendChild(titleEl);
          if (subText) {
            const subEl = document.createElement('div');
            subEl.className = 'list-item-sub';
            subEl.textContent = subText;
            main.appendChild(subEl);
          }
          const btn = document.createElement('button');
          btn.className = btnClass;
          btn.type = 'button';
          btn.textContent = btnText;
          btn.onclick = onClick;
          row.appendChild(main);
          row.appendChild(btn);
          return row;
        }

        if (data.parent) {
          localList.appendChild(
            makeListRow('📁 .. (Parent folder)', '', 'Up', 'btn-secondary btn-sm', () => loadLocalDir(data.parent))
          );
        }

        for (const f of data.folders) {
          localList.appendChild(
            makeListRow('📁 ' + f.name, '', 'Open', 'btn-secondary btn-sm', () => loadLocalDir(f.path))
          );
        }

        for (const v of data.files) {
          const badge = v.needs_remux ? ' • auto ffmpeg HLS' : ' • direct';
          const subTag = v.subtitle ? ' • CC' : '';
          const sub = `${v.size_mb} MB • ${v.ext.toUpperCase()}${badge}${subTag}`;
          const row = makeListRow('🎬 ' + v.name, sub, 'Cast', 'btn-primary btn-sm', () => castLocalFile(v.path, v.name));
          const qBtn = document.createElement('button');
          qBtn.className = 'btn-secondary btn-sm';
          qBtn.type = 'button';
          qBtn.textContent = '+ Queue';
          qBtn.onclick = () => addToQueue(v.name, v.path, 'local');
          row.insertBefore(qBtn, row.lastChild);
          localList.appendChild(row);
        }

        if (!data.folders.length && !data.files.length) {
          localList.innerHTML = '<div class="list-item"><span class="list-item-sub">No subfolders or video files in this directory.</span></div>';
        }
      } catch (err) {
        setStatus(err.message, 'err');
      }
    }

    async function castLocalFile(filePath, fileName) {
      const target = getTargetPayload();
      const label = DEVICE_META[activeDevice].label;
      if (!target.target_ip) return setStatus(`Please scan for a ${label} or enter its IP address first.`, 'err');
      setStatus(`Preparing "${fileName}" for ${label}...`, 'info');
      try {
        const res = await fetch('/api/local/cast', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            ...target,
            path: filePath,
            force_remux: localForceRemux.checked,
            use_hw_encode: useHwEncodeCheckbox.checked,
            use_subtitles: localSubtitles.checked,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Failed to cast local file');
        showMediaInfo(data);
        setStatus(`Casting "${data.title}" to ${label} (${target.target_ip})!`, 'ok');
      } catch (err) {
        setStatus(err.message, 'err');
      }
    }

    // IPTV / M3U
    function renderM3uChannels() {
      const q = m3uFilter.value.trim().toLowerCase();
      const filtered = q
        ? m3uChannels.filter((c) => c.name.toLowerCase().includes(q) || c.group.toLowerCase().includes(q))
        : m3uChannels;

      m3uList.innerHTML = '';
      if (!filtered.length) {
        m3uList.innerHTML = '<div class="list-item"><span class="list-item-sub">No matching channels.</span></div>';
        return;
      }
      for (const ch of filtered.slice(0, 200)) {
        const row = document.createElement('div');
        row.className = 'list-item';
        const main = document.createElement('div');
        main.className = 'list-item-main';
        const titleEl = document.createElement('div');
        titleEl.className = 'list-item-title';
        titleEl.textContent = ch.name;
        const subEl = document.createElement('div');
        subEl.className = 'list-item-sub';
        subEl.textContent = ch.group ? `${ch.group} • ${ch.url}` : ch.url;
        main.appendChild(titleEl);
        main.appendChild(subEl);
        const btn = document.createElement('button');
        btn.className = 'btn-primary btn-sm';
        btn.type = 'button';
        btn.textContent = 'Cast';
        btn.onclick = () => castM3uChannel(ch);
        row.appendChild(main);
        row.appendChild(btn);
        m3uList.appendChild(row);
      }
    }

    async function loadM3u(payload) {
      setStatus('Loading M3U playlist...', 'info');
      try {
        const res = await fetch('/api/m3u/parse', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Failed to parse M3U');
        m3uChannels = data.channels || [];
        renderM3uChannels();
        setStatus(`Loaded ${m3uChannels.length} channel(s).`, 'ok');
      } catch (err) {
        setStatus(err.message, 'err');
      }
    }

    async function castM3uChannel(ch) {
      const target = getTargetPayload();
      const label = DEVICE_META[activeDevice].label;
      if (!target.target_ip) return setStatus(`Please scan for a ${label} or enter its IP address first.`, 'err');
      setStatus(`Casting "${ch.name}" to ${label}...`, 'info');
      try {
        const res = await fetch('/api/cast', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            ...target,
            url: ch.url,
            title_override: ch.name,
            extractor_mode: 'direct',
            native_app: false,
            use_proxy: false,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Cast failed');
        showMediaInfo(data);
        setStatus(`Casting "${ch.name}" to ${label} (${target.target_ip})!`, 'ok');
      } catch (err) {
        setStatus(err.message, 'err');
      }
    }

    // Live Tab / Screen Capture -> ffmpeg HLS -> Roku
    async function startLiveCapture() {
      const target = getTargetPayload();
      const label = DEVICE_META[activeDevice].label;
      if (!target.target_ip) return setStatus(`Please scan for a ${label} or enter its IP address first.`, 'err');
      if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) {
        return setStatus('Your browser does not support screen/tab capture here. Open http://localhost:8088 in Chrome, Edge, or Firefox.', 'err');
      }

      const h = captureQuality.value === '1080' ? 1080 : 720;
      const w = captureQuality.value === '1080' ? 1920 : 1280;

      try {
        captureStream = await navigator.mediaDevices.getDisplayMedia({
          video: { width: { ideal: w }, height: { ideal: h }, frameRate: { ideal: 30 } },
          audio: true,
        });
      } catch (err) {
        return setStatus('Tab/screen capture cancelled: ' + err.message, 'info');
      }

      captureStartBtn.disabled = true;
      captureStopBtn.disabled = false;
      captureCastSent = false;
      captureUploadChain = Promise.resolve();
      setStatus('Starting live HLS encoder — buffering first few seconds for Roku...', 'info');

      try {
        const startRes = await fetch('/api/capture/start', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ...target, use_hw_encode: useHwEncodeCheckbox.checked }),
        });
        const startData = await startRes.json();
        if (!startRes.ok) throw new Error(startData.error || 'Could not start capture encoder');
        captureJobId = startData.job_id;
        const hlsUrl = startData.hls_url;

        const preferredTypes = [
          'video/webm;codecs=vp8,opus',
          'video/webm;codecs=vp9,opus',
          'video/webm',
        ];
        const mimeType = preferredTypes.find((t) => MediaRecorder.isTypeSupported(t)) || '';
        captureRecorder = new MediaRecorder(
          captureStream,
          mimeType ? { mimeType, videoBitsPerSecond: h === 1080 ? 4_500_000 : 2_500_000 } : undefined
        );

        captureRecorder.ondataavailable = (ev) => {
          if (!ev.data || !ev.data.size || !captureJobId) return;
          const jobId = captureJobId;
          const blob = ev.data;
          captureUploadChain = captureUploadChain.then(async () => {
            if (captureJobId !== jobId) return;
            const res = await fetch('/api/capture/chunk?job_id=' + encodeURIComponent(jobId), {
              method: 'POST',
              headers: { 'Content-Type': 'application/octet-stream' },
              body: blob,
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.error || 'Chunk upload failed');
            if (data.ready && !captureCastSent) {
              captureCastSent = true;
              const castRes = await fetch('/api/capture/cast', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ...target, job_id: jobId, hls_url: hlsUrl }),
              });
              const castData = await castRes.json();
              if (!castRes.ok) throw new Error(castData.error || 'Failed to cast live stream');
              showMediaInfo(castData);
              setStatus(`Live casting browser tab/screen to ${label} (${target.target_ip})!`, 'ok');
            }
          }).catch((err) => {
            setStatus(err.message, 'err');
            stopLiveCapture();
          });
        };

        captureStream.getVideoTracks().forEach((track) => {
          track.addEventListener('ended', () => stopLiveCapture());
        });

        captureRecorder.start(1000);
      } catch (err) {
        setStatus(err.message, 'err');
        await stopLiveCapture();
      }
    }

    async function stopLiveCapture() {
      const hadJob = Boolean(captureJobId);
      captureJobId = null;
      captureCastSent = false;
      try { if (captureRecorder && captureRecorder.state !== 'inactive') captureRecorder.stop(); } catch {}
      captureRecorder = null;
      if (captureStream) {
        captureStream.getTracks().forEach((t) => t.stop());
        captureStream = null;
      }
      captureStartBtn.disabled = false;
      captureStopBtn.disabled = true;
      if (hadJob) {
        try { await fetch('/api/capture/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }); } catch {}
        setStatus('Stopped live tab/screen cast.', 'info');
      }
    }

    captureStartBtn.addEventListener('click', startLiveCapture);
    captureStopBtn.addEventListener('click', stopLiveCapture);

    scanBtn.addEventListener('click', scanRokus);
    castBtn.addEventListener('click', () => runCast(true));
    extractBtn.addEventListener('click', () => runCast(false));
    localLoadBtn.addEventListener('click', () => loadLocalDir(localDirInput.value));
    m3uLoadBtn.addEventListener('click', () => {
      const url = m3uUrlInput.value.trim();
      if (!url) return setStatus('Enter an M3U playlist URL first.', 'err');
      loadM3u({ url });
    });
    m3uParseRawBtn.addEventListener('click', () => {
      const content = m3uRawInput.value.trim();
      if (!content) return setStatus('Paste M3U playlist text first.', 'err');
      loadM3u({ content });
    });
    m3uFilter.addEventListener('input', renderM3uChannels);

    videoUrlInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') runCast(true); });
    localDirInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') loadLocalDir(localDirInput.value); });

    document.querySelectorAll('[data-key]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const target = getTargetPayload();
        const label = DEVICE_META[activeDevice].label;
        if (!target.target_ip) return setStatus(`Enter or select a ${label} IP first.`, 'err');
        try {
          const res = await fetch('/api/keypress', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ ...target, key: btn.dataset.key }),
          });
          const data = await res.json();
          if (!res.ok) throw new Error(data.error || 'Keypress failed');
        } catch (err) {
          setStatus(err.message, 'err');
        }
      });
    });

    // Quality / Resolution Picker
    async function loadFormats() {
      const url = videoUrlInput.value.trim();
      if (!url) return setStatus('Paste a video URL first to load available qualities.', 'err');
      formatsBtn.disabled = true;
      setStatus('Checking available video qualities...', 'info');
      try {
        const res = await fetch('/api/formats', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ url }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Could not load formats');
        formatIdSelect.innerHTML = '<option value="">Auto (Best Compatible)</option>';
        for (const f of data.formats || []) {
          const opt = document.createElement('option');
          opt.value = f.id;
          opt.textContent = f.label;
          formatIdSelect.appendChild(opt);
        }
        formatPickerWrap.style.display = 'block';
        setStatus(`Loaded ${(data.formats || []).length} quality option(s) for "${data.title}".`, 'ok');
      } catch (err) {
        setStatus(err.message, 'err');
      } finally {
        formatsBtn.disabled = false;
      }
    }

    // Queue, Favorites, History
    function renderSimpleList(container, items, emptyText, buttonsBuilder) {
      container.innerHTML = '';
      if (!items || !items.length) {
        const row = document.createElement('div');
        row.className = 'list-item';
        const span = document.createElement('span');
        span.className = 'list-item-sub';
        span.textContent = emptyText;
        row.appendChild(span);
        container.appendChild(row);
        return;
      }
      for (const item of items) {
        const row = document.createElement('div');
        row.className = 'list-item';
        const main = document.createElement('div');
        main.className = 'list-item-main';
        const t = document.createElement('div');
        t.className = 'list-item-title';
        t.textContent = item.title || item.url;
        const s = document.createElement('div');
        s.className = 'list-item-sub';
        s.textContent = item.url;
        main.appendChild(t);
        main.appendChild(s);
        row.appendChild(main);
        const grp = document.createElement('div');
        grp.className = 'btn-group';
        buttonsBuilder(item).forEach((b) => grp.appendChild(b));
        row.appendChild(grp);
        container.appendChild(row);
      }
    }

    function mkBtn(text, cls, fn) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = cls;
      b.textContent = text;
      b.onclick = fn;
      return b;
    }

    async function castSavedItem(item) {
      if (item.kind === 'local') {
        await castLocalFile(item.url, item.title);
      } else {
        videoUrlInput.value = item.url;
        if (item.kind === 'direct') extractorModeSelect.value = 'direct';
        await runCast(true);
      }
    }

    function renderState(data) {
      renderSimpleList(queueList, data.queue, 'Queue is empty. Add videos with "+ Queue".', (item) => [
        mkBtn('Cast', 'btn-primary btn-sm', () => castSavedItem(item)),
        mkBtn('✕', 'btn-secondary btn-sm', async () => {
          const r = await fetch('/api/queue/remove', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: item.id }) });
          if (r.ok) renderState(await r.json());
        }),
      ]);
      renderSimpleList(favList, data.favorites, 'No favorites yet. Click "★ Favorite" on any URL.', (item) => [
        mkBtn('Cast', 'btn-primary btn-sm', () => castSavedItem(item)),
        mkBtn('+ Q', 'btn-secondary btn-sm', () => addToQueue(item.title, item.url, item.kind)),
        mkBtn('✕', 'btn-secondary btn-sm', async () => {
          const r = await fetch('/api/favorites/remove', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: item.id }) });
          if (r.ok) renderState(await r.json());
        }),
      ]);
      renderSimpleList(historyList, data.history, 'No recent casts yet.', (item) => [
        mkBtn('Cast', 'btn-primary btn-sm', () => castSavedItem(item)),
        mkBtn('★', 'btn-secondary btn-sm', () => addFavorite(item.title, item.url, item.kind)),
      ]);
    }

    async function loadState() {
      try {
        const res = await fetch('/api/state');
        if (res.ok) renderState(await res.json());
      } catch {}
    }

    async function addToQueue(title, url, kind = 'web') {
      if (!url) return setStatus('Enter a URL first.', 'err');
      const res = await fetch('/api/queue/add', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: title || url, url, kind }),
      });
      if (res.ok) {
        renderState(await res.json());
        setStatus(`Added "${title || url}" to queue.`, 'ok');
      }
    }

    async function addFavorite(title, url, kind = 'web') {
      if (!url) return setStatus('Enter a URL first.', 'err');
      const res = await fetch('/api/favorites/add', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: title || url, url, kind }),
      });
      if (res.ok) {
        renderState(await res.json());
        setStatus(`Saved "${title || url}" to favorites.`, 'ok');
      }
    }

    async function loadPhoneRemote() {
      try {
        const res = await fetch('/api/phone-remote');
        if (!res.ok) return;
        const data = await res.json();
        phoneUrlText.textContent = data.lan_url;
        if (data.qr_svg) {
          qrImg.src = data.qr_svg;
          qrImg.style.display = 'block';
        }
        if (data.allow_lan_ui) {
          phonePinText.textContent = data.pin ? `Phone Remote PIN: ${data.pin}` : 'Phone Remote is enabled (no PIN).';
          phoneHintText.textContent = 'Scan this QR code on your phone (connected to the same Wi-Fi) to open the remote.';
        } else {
          phonePinText.textContent = 'LAN Phone Remote is currently disabled for security.';
          phoneHintText.textContent = 'To enable it, start the server with: python3 roku_caster.py --allow-lan-ui (auto-generates a 4-digit PIN).';
        }
      } catch {}
    }

    async function pollEncoderStatus() {
      try {
        const res = await fetch('/api/status');
        if (!res.ok) return;
        const st = await res.json();
        if (st.active) {
          encoderText.textContent = `ffmpeg active: ${st.mode} (${st.encoder}) • ${st.elapsed_s}s`;
          encoderBar.classList.add('show');
        } else {
          encoderBar.classList.remove('show');
        }
      } catch {}
    }

    pinInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') pinSubmitBtn.click(); });
    pinSubmitBtn.addEventListener('click', async () => {
      pinErr.textContent = '';
      const res = await fetch('/api/auth/pin', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin: pinInput.value.trim() }),
      });
      if (res.ok) {
        pinOverlay.classList.remove('show');
        // Local Media Library, Scanner & Menu System
    document.querySelectorAll('#localSubTabs [data-localview]').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('#localSubTabs [data-localview]').forEach((b) => b.classList.remove('active'));
        document.querySelectorAll('#tab-local .subpanel').forEach((p) => p.classList.remove('active'));
        btn.classList.add('active');
        document.getElementById('localview-' + btn.dataset.localview).classList.add('active');
        if (btn.dataset.localview === 'browse' && !localDirInput.value) loadLocalDir('');
      });
    });

    document.querySelectorAll('#libCategoryPills [data-cat]').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('#libCategoryPills [data-cat]').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        activeLibCategory = btn.dataset.cat;
        renderLibrary();
      });
    });

    function renderFoldersManager() {
      const savedPaths = new Set((libraryData.folders || []).map((f) => f.path));

      // Suggested quick-add chips (including detected external drives / SD cards)
      suggestedFoldersRow.innerHTML = '';
      for (const s of libraryData.suggested || []) {
        const chip = document.createElement('button');
        chip.type = 'button';
        chip.className = savedPaths.has(s.path) ? 'pill-btn active' : 'pill-btn';
        chip.textContent = (savedPaths.has(s.path) ? '✓ ' : '+ ') + s.label;
        chip.title = s.path;
        chip.onclick = () => addLibraryFolder(s.path, s.label);
        suggestedFoldersRow.appendChild(chip);
      }

      // Folder filter dropdown in Library view
      const prevFilter = libFolderFilter.value;
      libFolderFilter.innerHTML = '<option value="">All Folders</option>';
      for (const f of libraryData.folders || []) {
        const opt = document.createElement('option');
        opt.value = f.label;
        opt.textContent = f.label;
        libFolderFilter.appendChild(opt);
      }
      libFolderFilter.value = prevFilter;

      // Saved scan folders list
      savedFoldersList.innerHTML = '';
      if (!(libraryData.folders || []).length) {
        const row = document.createElement('div');
        row.className = 'list-item';
        const sp = document.createElement('span');
        sp.className = 'list-item-sub';
        sp.textContent = 'No media folders saved yet. Click a quick-add button above or add a path.';
        row.appendChild(sp);
        savedFoldersList.appendChild(row);
        return;
      }
      for (const f of libraryData.folders) {
        const row = document.createElement('div');
        row.className = 'list-item';
        const main = document.createElement('div');
        main.className = 'list-item-main';
        const t = document.createElement('div');
        t.className = 'list-item-title';
        t.textContent = '📁 ' + f.label;
        const sub = document.createElement('div');
        sub.className = 'list-item-sub';
        sub.textContent = f.path;
        main.appendChild(t);
        main.appendChild(sub);
        const rm = document.createElement('button');
        rm.type = 'button';
        rm.className = 'btn-secondary btn-sm';
        rm.textContent = 'Remove';
        rm.onclick = () => removeLibraryFolder(f.path);
        row.appendChild(main);
        row.appendChild(rm);
        savedFoldersList.appendChild(row);
      }
    }

    function renderLibrary() {
      const allItems = libraryData.items || [];
      libCount.textContent = String(allItems.length);
      const q = libSearchInput.value.trim().toLowerCase();
      const folderFilter = libFolderFilter.value;
      const sortMode = libSortSelect.value;

      let filtered = allItems.filter((item) => {
        if (activeLibCategory === 'movie' && item.category !== 'movie') return false;
        if (activeLibCategory === 'tv' && item.category !== 'tv') return false;
        if (activeLibCategory === 'subtitles' && !item.subtitle) return false;
        if (folderFilter && item.folder_label !== folderFilter) return false;
        if (q) {
          const hay = `${item.title} ${item.name} ${item.subfolder} ${item.folder_label}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });

      if (activeLibCategory === 'recent' || sortMode === 'newest') {
        filtered = [...filtered].sort((a, b) => (b.mtime || 0) - (a.mtime || 0));
      } else if (sortMode === 'largest') {
        filtered = [...filtered].sort((a, b) => (b.size_mb || 0) - (a.size_mb || 0));
      } else {
        filtered = [...filtered].sort((a, b) => (a.title || '').localeCompare(b.title || ''));
      }

      libraryList.innerHTML = '';
      if (!filtered.length) {
        const row = document.createElement('div');
        row.className = 'list-item';
        const sp = document.createElement('span');
        sp.className = 'list-item-sub';
        sp.textContent = allItems.length
          ? 'No videos match your current filter/search.'
          : 'Library is empty. Pick folders in "Scan Folders" and click "Scan Media".';
        row.appendChild(sp);
        libraryList.appendChild(row);
        return;
      }

      for (const v of filtered.slice(0, 250)) {
        const row = document.createElement('div');
        row.className = 'list-item';
        const main = document.createElement('div');
        main.className = 'list-item-main';
        const t = document.createElement('div');
        t.className = 'list-item-title';
        t.textContent = (v.category === 'tv' ? '📺 ' : '🎬 ') + v.title;
        const parts = [v.folder_label];
        if (v.subfolder) parts.push(v.subfolder);
        parts.push(`${v.size_mb} MB`);
        parts.push(v.ext.toUpperCase());
        if (v.subtitle) parts.push('CC');
        if (v.needs_remux) parts.push('auto HLS');
        const sub = document.createElement('div');
        sub.className = 'list-item-sub';
        sub.textContent = parts.join(' • ');
        main.appendChild(t);
        main.appendChild(sub);

        const grp = document.createElement('div');
        grp.className = 'btn-group';
        grp.appendChild(mkBtn('Cast', 'btn-primary btn-sm', () => castLocalFile(v.path, v.title)));
        grp.appendChild(mkBtn('+ Q', 'btn-secondary btn-sm', () => addToQueue(v.title, v.path, 'local')));
        grp.appendChild(mkBtn('★', 'btn-secondary btn-sm', () => addFavorite(v.title, v.path, 'local')));

        row.appendChild(main);
        row.appendChild(grp);
        libraryList.appendChild(row);
      }
    }

    async function loadLibrary() {
      try {
        const res = await fetch('/api/local/library');
        if (!res.ok) return;
        libraryData = await res.json();
        renderFoldersManager();
        renderLibrary();
      } catch {}
    }

    async function addLibraryFolder(path, label = '') {
      if (!path) return setStatus('Enter a folder path first.', 'err');
      try {
        const res = await fetch('/api/local/folders/add', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path, label }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Could not add folder');
        libraryData = data;
        addMediaFolderInput.value = '';
        renderFoldersManager();
        setStatus(`Added folder "${path}". Click "Scan Media" to index videos.`, 'ok');
      } catch (err) {
        setStatus(err.message, 'err');
      }
    }

    async function removeLibraryFolder(path) {
      try {
        const res = await fetch('/api/local/folders/remove', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path }),
        });
        if (res.ok) {
          libraryData = await res.json();
          renderFoldersManager();
          setStatus('Removed folder from scan list.', 'info');
        }
      } catch {}
    }

    async function scanMediaLibrary() {
      scanLibraryBtn.disabled = true;
      scanLibraryBtn.textContent = 'Scanning...';
      setStatus('Scanning saved media folders...', 'info');
      try {
        const res = await fetch('/api/local/scan', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: '{}',
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Scan failed');
        libraryData = data;
        renderFoldersManager();
        renderLibrary();
        setStatus(`Scan complete! Indexed ${data.scanned_count} video(s) across ${(data.folders || []).length} folder(s).`, 'ok');
      } catch (err) {
        setStatus(err.message, 'err');
      } finally {
        scanLibraryBtn.disabled = false;
        scanLibraryBtn.textContent = 'Scan Media';
      }
    }

    scanLibraryBtn.addEventListener('click', scanMediaLibrary);
    addMediaFolderBtn.addEventListener('click', () => addLibraryFolder(addMediaFolderInput.value.trim()));
    addCurrentDirBtn.addEventListener('click', () => addLibraryFolder(localDirInput.value.trim()));
    libSearchInput.addEventListener('input', renderLibrary);
    libFolderFilter.addEventListener('change', renderLibrary);
    libSortSelect.addEventListener('change', renderLibrary);

    loadCapabilities();
        applyDeviceTab(activeDevice, true);
      } else {
        pinErr.textContent = 'Incorrect PIN. Check the PIN shown on your computer.';
      }
    });

    formatsBtn.addEventListener('click', loadFormats);
    webQueueBtn.addEventListener('click', () => addToQueue(videoUrlInput.value.trim(), videoUrlInput.value.trim(), extractorModeSelect.value === 'direct' ? 'direct' : 'web'));
    webFavBtn.addEventListener('click', () => addFavorite(videoUrlInput.value.trim(), videoUrlInput.value.trim(), extractorModeSelect.value === 'direct' ? 'direct' : 'web'));
    playNextBtn.addEventListener('click', async () => {
      const target = getTargetPayload();
      if (!target.target_ip) return setStatus('Select or enter a target device IP first.', 'err');
      setStatus('Playing next item from queue...', 'info');
      const res = await fetch('/api/queue/next', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...target, use_hw_encode: useHwEncodeCheckbox.checked, use_subtitles: localSubtitles.checked }),
      });
      const data = await res.json();
      if (!res.ok) return setStatus(data.error || 'Queue error', 'err');
      showMediaInfo(data);
      setStatus(`Casting "${data.title}" from queue!`, 'ok');
      loadState();
    });
    clearQueueBtn.addEventListener('click', async () => {
      const r = await fetch('/api/queue/clear', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      if (r.ok) renderState(await r.json());
    });
    clearHistoryBtn.addEventListener('click', async () => {
      const r = await fetch('/api/history/clear', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      if (r.ok) renderState(await r.json());
    });
    stopStreamBtn.addEventListener('click', async () => {
      await fetch('/api/stream/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      encoderBar.classList.remove('show');
      setStatus('Stopped active ffmpeg stream.', 'info');
    });

    // Local Media Library, Scanner & Menu System
    document.querySelectorAll('#localSubTabs [data-localview]').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('#localSubTabs [data-localview]').forEach((b) => b.classList.remove('active'));
        document.querySelectorAll('#tab-local .subpanel').forEach((p) => p.classList.remove('active'));
        btn.classList.add('active');
        document.getElementById('localview-' + btn.dataset.localview).classList.add('active');
        if (btn.dataset.localview === 'browse' && !localDirInput.value) loadLocalDir('');
      });
    });

    document.querySelectorAll('#libCategoryPills [data-cat]').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('#libCategoryPills [data-cat]').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        activeLibCategory = btn.dataset.cat;
        renderLibrary();
      });
    });

    function renderFoldersManager() {
      const savedPaths = new Set((libraryData.folders || []).map((f) => f.path));

      // Suggested quick-add chips (including detected external drives / SD cards)
      suggestedFoldersRow.innerHTML = '';
      for (const s of libraryData.suggested || []) {
        const chip = document.createElement('button');
        chip.type = 'button';
        chip.className = savedPaths.has(s.path) ? 'pill-btn active' : 'pill-btn';
        chip.textContent = (savedPaths.has(s.path) ? '✓ ' : '+ ') + s.label;
        chip.title = s.path;
        chip.onclick = () => addLibraryFolder(s.path, s.label);
        suggestedFoldersRow.appendChild(chip);
      }

      // Folder filter dropdown in Library view
      const prevFilter = libFolderFilter.value;
      libFolderFilter.innerHTML = '<option value="">All Folders</option>';
      for (const f of libraryData.folders || []) {
        const opt = document.createElement('option');
        opt.value = f.label;
        opt.textContent = f.label;
        libFolderFilter.appendChild(opt);
      }
      libFolderFilter.value = prevFilter;

      // Saved scan folders list
      savedFoldersList.innerHTML = '';
      if (!(libraryData.folders || []).length) {
        const row = document.createElement('div');
        row.className = 'list-item';
        const sp = document.createElement('span');
        sp.className = 'list-item-sub';
        sp.textContent = 'No media folders saved yet. Click a quick-add button above or add a path.';
        row.appendChild(sp);
        savedFoldersList.appendChild(row);
        return;
      }
      for (const f of libraryData.folders) {
        const row = document.createElement('div');
        row.className = 'list-item';
        const main = document.createElement('div');
        main.className = 'list-item-main';
        const t = document.createElement('div');
        t.className = 'list-item-title';
        t.textContent = '📁 ' + f.label;
        const sub = document.createElement('div');
        sub.className = 'list-item-sub';
        sub.textContent = f.path;
        main.appendChild(t);
        main.appendChild(sub);
        const rm = document.createElement('button');
        rm.type = 'button';
        rm.className = 'btn-secondary btn-sm';
        rm.textContent = 'Remove';
        rm.onclick = () => removeLibraryFolder(f.path);
        row.appendChild(main);
        row.appendChild(rm);
        savedFoldersList.appendChild(row);
      }
    }

    function renderLibrary() {
      const allItems = libraryData.items || [];
      libCount.textContent = String(allItems.length);
      const q = libSearchInput.value.trim().toLowerCase();
      const folderFilter = libFolderFilter.value;
      const sortMode = libSortSelect.value;

      let filtered = allItems.filter((item) => {
        if (activeLibCategory === 'movie' && item.category !== 'movie') return false;
        if (activeLibCategory === 'tv' && item.category !== 'tv') return false;
        if (activeLibCategory === 'subtitles' && !item.subtitle) return false;
        if (folderFilter && item.folder_label !== folderFilter) return false;
        if (q) {
          const hay = `${item.title} ${item.name} ${item.subfolder} ${item.folder_label}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });

      if (activeLibCategory === 'recent' || sortMode === 'newest') {
        filtered = [...filtered].sort((a, b) => (b.mtime || 0) - (a.mtime || 0));
      } else if (sortMode === 'largest') {
        filtered = [...filtered].sort((a, b) => (b.size_mb || 0) - (a.size_mb || 0));
      } else {
        filtered = [...filtered].sort((a, b) => (a.title || '').localeCompare(b.title || ''));
      }

      libraryList.innerHTML = '';
      if (!filtered.length) {
        const row = document.createElement('div');
        row.className = 'list-item';
        const sp = document.createElement('span');
        sp.className = 'list-item-sub';
        sp.textContent = allItems.length
          ? 'No videos match your current filter/search.'
          : 'Library is empty. Pick folders in "Scan Folders" and click "Scan Media".';
        row.appendChild(sp);
        libraryList.appendChild(row);
        return;
      }

      for (const v of filtered.slice(0, 250)) {
        const row = document.createElement('div');
        row.className = 'list-item';
        const main = document.createElement('div');
        main.className = 'list-item-main';
        const t = document.createElement('div');
        t.className = 'list-item-title';
        t.textContent = (v.category === 'tv' ? '📺 ' : '🎬 ') + v.title;
        const parts = [v.folder_label];
        if (v.subfolder) parts.push(v.subfolder);
        parts.push(`${v.size_mb} MB`);
        parts.push(v.ext.toUpperCase());
        if (v.subtitle) parts.push('CC');
        if (v.needs_remux) parts.push('auto HLS');
        const sub = document.createElement('div');
        sub.className = 'list-item-sub';
        sub.textContent = parts.join(' • ');
        main.appendChild(t);
        main.appendChild(sub);

        const grp = document.createElement('div');
        grp.className = 'btn-group';
        grp.appendChild(mkBtn('Cast', 'btn-primary btn-sm', () => castLocalFile(v.path, v.title)));
        grp.appendChild(mkBtn('+ Q', 'btn-secondary btn-sm', () => addToQueue(v.title, v.path, 'local')));
        grp.appendChild(mkBtn('★', 'btn-secondary btn-sm', () => addFavorite(v.title, v.path, 'local')));

        row.appendChild(main);
        row.appendChild(grp);
        libraryList.appendChild(row);
      }
    }

    async function loadLibrary() {
      try {
        const res = await fetch('/api/local/library');
        if (!res.ok) return;
        libraryData = await res.json();
        renderFoldersManager();
        renderLibrary();
      } catch {}
    }

    async function addLibraryFolder(path, label = '') {
      if (!path) return setStatus('Enter a folder path first.', 'err');
      try {
        const res = await fetch('/api/local/folders/add', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path, label }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Could not add folder');
        libraryData = data;
        addMediaFolderInput.value = '';
        renderFoldersManager();
        setStatus(`Added folder "${path}". Click "Scan Media" to index videos.`, 'ok');
      } catch (err) {
        setStatus(err.message, 'err');
      }
    }

    async function removeLibraryFolder(path) {
      try {
        const res = await fetch('/api/local/folders/remove', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path }),
        });
        if (res.ok) {
          libraryData = await res.json();
          renderFoldersManager();
          setStatus('Removed folder from scan list.', 'info');
        }
      } catch {}
    }

    async function scanMediaLibrary() {
      scanLibraryBtn.disabled = true;
      scanLibraryBtn.textContent = 'Scanning...';
      setStatus('Scanning saved media folders...', 'info');
      try {
        const res = await fetch('/api/local/scan', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: '{}',
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Scan failed');
        libraryData = data;
        renderFoldersManager();
        renderLibrary();
        setStatus(`Scan complete! Indexed ${data.scanned_count} video(s) across ${(data.folders || []).length} folder(s).`, 'ok');
      } catch (err) {
        setStatus(err.message, 'err');
      } finally {
        scanLibraryBtn.disabled = false;
        scanLibraryBtn.textContent = 'Scan Media';
      }
    }

    scanLibraryBtn.addEventListener('click', scanMediaLibrary);
    addMediaFolderBtn.addEventListener('click', () => addLibraryFolder(addMediaFolderInput.value.trim()));
    addCurrentDirBtn.addEventListener('click', () => addLibraryFolder(localDirInput.value.trim()));
    libSearchInput.addEventListener('input', renderLibrary);
    libFolderFilter.addEventListener('change', renderLibrary);
    libSortSelect.addEventListener('change', renderLibrary);

    loadCapabilities();
    applyDeviceTab(activeDevice, true);
    setInterval(pollEncoderStatus, 4000);
  </script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# HTTP Request Handler
# ---------------------------------------------------------------------------

class RokuCasterHandler(BaseHTTPRequestHandler):
    server_version = f"UniversalLANCaster/{APP_VERSION}"

    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write(f"[{self.log_date_time_string()}] {self.address_string()} - {format % args}\n")

    def _is_loopback_client(self) -> bool:
        client_ip = (self.client_address[0] or "").strip()
        try:
            return ipaddress.ip_address(client_ip).is_loopback
        except ValueError:
            return False

    def _has_valid_pin_cookie(self) -> bool:
        if not LAN_PIN:
            return True
        raw_cookie = self.headers.get("Cookie") or ""
        if not raw_cookie:
            return False
        jar = SimpleCookie()
        try:
            jar.load(raw_cookie)
        except Exception:
            return False
        morsel = jar.get("caster_auth")
        return bool(morsel and morsel.value in AUTH_TOKENS)

    def _is_control_client_allowed(self) -> bool:
        if self._is_loopback_client():
            return True
        return ALLOW_LAN_UI

    def _is_valid_host_header(self) -> bool:
        host = (self.headers.get("Host") or "").strip()
        if not host or any(ch in host for ch in (" ", "\t", "/", "\\", "@")):
            return False
        if host.startswith("["):
            match = re.fullmatch(r"\[([^\]]+)\](?::(\d+))?", host)
            if not match:
                return False
            ip_str, port_str = match.group(1), match.group(2)
            try:
                if ipaddress.ip_address(ip_str).version != 6:
                    return False
            except ValueError:
                return False
            if port_str is not None and not (1 <= int(port_str) <= 65535):
                return False
            return True
        parts = host.split(":")
        if len(parts) > 2:
            return False
        hostname = parts[0].lower()
        if not hostname:
            return False
        if len(parts) == 2:
            if not parts[1].isdigit() or not (1 <= int(parts[1]) <= 65535):
                return False
        if hostname == "localhost":
            return True
        try:
            return ipaddress.ip_address(hostname).version == 4
        except ValueError:
            return False

    def _is_allowed_origin(self, origin: str) -> bool:
        origin = origin.strip()
        if not origin:
            return False
        if re.fullmatch(r"(chrome|moz)-extension://[A-Za-z0-9._-]+", origin):
            return True
        try:
            parsed = urllib.parse.urlsplit(origin)
        except ValueError:
            return False
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or parsed.password is not None
        ):
            return False
        try:
            _ = parsed.port
        except ValueError:
            return False
        hostname = (parsed.hostname or "").lower()
        if hostname in {"localhost", "127.0.0.1", "::1"}:
            return True
        host = (self.headers.get("Host") or "").strip()
        if self._is_valid_host_header() and parsed.netloc.lower() == host.lower():
            return True
        return False

    def _require_valid_host_and_origin(self) -> bool:
        if not self._is_valid_host_header():
            self._send_json(403, {"error": "Forbidden Host header."})
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if origin and not self._is_allowed_origin(origin):
            self._send_json(403, {"error": "Forbidden Origin header."})
            return False
        return True

    def _require_json_content_type(self) -> bool:
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            self._send_json(415, {"error": "Content-Type must be application/json."})
            return False
        return True

    def _require_control_access(self, allow_unauthed_html: bool = False) -> bool:
        if not self._is_control_client_allowed():
            self._send_json(
                403,
                {"error": "Control API is restricted to localhost. Start with --allow-lan-ui to enable Phone Remote."},
            )
            return False
        if not self._require_valid_host_and_origin():
            return False
        if not self._is_loopback_client() and LAN_PIN and not allow_unauthed_html and not self._has_valid_pin_cookie():
            self._send_json(401, {"error": "PIN required", "pin_required": True})
            return False
        return True

    def _send_cors_headers(self) -> None:
        origin = (self.headers.get("Origin") or "").strip()
        if origin and self._is_valid_host_header() and self._is_allowed_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_OPTIONS(self) -> None:
        if not self._is_control_client_allowed():
            self.send_error(403, "Forbidden")
            return
        if not self._require_valid_host_and_origin():
            return
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        if status >= 400 and payload.get("error"):
            sys.stderr.write(f"[ERROR {status}] {payload['error']}\n")
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header.") from exc
        if length <= 0:
            return {}
        if length > 5_242_880:
            raise ValueError("Request body too large.")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid JSON body.") from exc
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object.")
        return data

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)

        # Media endpoints must be reachable by the Roku on the LAN
        if parsed.path.startswith("/proxy/"):
            stream_id = parsed.path[len("/proxy/") :].split("/")[0]
            self._handle_proxy(stream_id, head_only=False)
            return

        if parsed.path.startswith("/local/"):
            token = parsed.path[len("/local/") :].split("/")[0]
            self._handle_local_stream(token, head_only=False)
            return

        if parsed.path.startswith("/hls/"):
            parts = parsed.path[len("/hls/") :].split("/")
            if len(parts) == 2:
                self._handle_hls_file(parts[0], parts[1], head_only=False)
                return

        if parsed.path.startswith("/sub/"):
            token = parsed.path[len("/sub/") :].split("/")[0]
            self._handle_subtitle_file(token, head_only=False)
            return

        if parsed.path in {"/", "/index.html"}:
            if not self._require_control_access(allow_unauthed_html=True):
                return
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        # Control API endpoints
        if not self._require_control_access():
            return

        if parsed.path == "/api/capabilities":
            self._send_json(200, get_capabilities())
            return

        if parsed.path == "/api/firefox-plugin/download":
            try:
                xpi_bytes = build_firefox_xpi_bytes()
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
                return
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Type", "application/x-xpinstall")
            self.send_header(
                "Content-Disposition",
                'attachment; filename="universal-lan-stream-caster-firefox.xpi"',
            )
            self.send_header("Content-Length", str(len(xpi_bytes)))
            self.end_headers()
            self.wfile.write(xpi_bytes)
            return

        if parsed.path == "/api/status":
            self._send_json(200, HLS_MANAGER.status())
            return

        if parsed.path == "/api/state":
            self._send_json(200, STATE_STORE.snapshot())
            return

        if parsed.path == "/api/phone-remote":
            lan_ip = get_primary_lan_ip()
            port = self.server.server_port  # type: ignore[attr-defined]
            lan_url = f"http://{lan_ip}:{port}"
            self._send_json(
                200,
                {
                    "lan_url": lan_url,
                    "allow_lan_ui": ALLOW_LAN_UI,
                    "pin": LAN_PIN if self._is_loopback_client() else ("••••" if LAN_PIN else ""),
                    "qr_svg": generate_qr_svg(lan_url),
                },
            )
            return

        if parsed.path == "/api/discover":
            qs = urllib.parse.parse_qs(parsed.query)
            device_type = (qs.get("device") or ["roku"])[0].strip().lower()
            try:
                self._send_json(200, {"device": device_type, "devices": backends.discover_devices(device_type)})
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if parsed.path == "/api/local/list":
            qs = urllib.parse.parse_qs(parsed.query)
            dir_arg = (qs.get("dir") or [""])[0]
            try:
                self._send_json(200, list_local_directory(dir_arg))
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if parsed.path == "/api/local/library":
            self._send_json(
                200,
                {
                    "folders": STATE_STORE.get_media_folders(),
                    "suggested": get_suggested_media_folders(),
                    "items": STATE_STORE.get_media_library(),
                },
            )
            return

        self.send_error(404, "Not Found")

    def do_HEAD(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/proxy/"):
            stream_id = parsed.path[len("/proxy/") :].split("/")[0]
            self._handle_proxy(stream_id, head_only=True)
            return
        if parsed.path.startswith("/local/"):
            token = parsed.path[len("/local/") :].split("/")[0]
            self._handle_local_stream(token, head_only=True)
            return
        if parsed.path.startswith("/hls/"):
            parts = parsed.path[len("/hls/") :].split("/")
            if len(parts) == 2:
                self._handle_hls_file(parts[0], parts[1], head_only=True)
                return
        self.send_error(404, "Not Found")

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)

        # PIN authentication endpoint with per-IP brute-force lockout
        if parsed.path == "/api/auth/pin":
            if not self._is_control_client_allowed():
                self._send_json(403, {"error": "LAN UI is disabled."})
                return
            if not self._require_valid_host_and_origin():
                return
            if not self._require_json_content_type():
                return
            client_ip = (self.client_address[0] or "unknown").strip()
            now = time.monotonic()
            fails, locked_until = PIN_FAILURES.get(client_ip, (0, 0.0))
            if locked_until > now:
                wait_s = int(locked_until - now) + 1
                self._send_json(429, {"error": f"Too many failed PIN attempts. Try again in {wait_s}s."})
                return
            try:
                body = self._read_json_body()
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            entered = str(body.get("pin", "")).strip()
            if LAN_PIN and not secrets.compare_digest(entered, LAN_PIN):
                fails += 1
                if fails >= PIN_MAX_ATTEMPTS:
                    PIN_FAILURES[client_ip] = (0, now + PIN_LOCKOUT_SECONDS)
                    self._send_json(429, {"error": f"Too many failed attempts. Locked for {int(PIN_LOCKOUT_SECONDS)}s."})
                else:
                    PIN_FAILURES[client_ip] = (fails, 0.0)
                    self._send_json(401, {"error": "Incorrect PIN."})
                return
            PIN_FAILURES.pop(client_ip, None)
            if len(AUTH_TOKENS) >= MAX_AUTH_TOKENS:
                AUTH_TOKENS.clear()
            token = secrets.token_urlsafe(24)
            AUTH_TOKENS.add(token)
            payload = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Set-Cookie", f"caster_auth={token}; HttpOnly; SameSite=Lax; Path=/")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        if not self._require_control_access():
            return

        # Raw binary WebM chunks for live browser tab/screen capture
        if parsed.path == "/api/capture/chunk":
            qs = urllib.parse.parse_qs(parsed.query)
            job_id = (qs.get("job_id") or [""])[0].strip()
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0 or length > 20_971_520:
                self._send_json(400, {"error": "Invalid chunk size."})
                return
            chunk = self.rfile.read(length)
            try:
                ready = HLS_MANAGER.write_capture_chunk(job_id, chunk)
                self._send_json(200, {"ok": True, "ready": ready})
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if not self._require_json_content_type():
            return

        try:
            body = self._read_json_body()
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
            return

        if parsed.path == "/api/capture/start":
            target_ip = str(body.get("target_ip") or body.get("roku_ip") or "").strip()
            use_hw = bool(body.get("use_hw_encode", False))
            try:
                target_ip = validate_ip(target_ip)
                job_id = HLS_MANAGER.start_live_capture(use_hw_encode=use_hw)
                local_ip = get_local_ip_for_target(target_ip)
                port = self.server.server_port  # type: ignore[attr-defined]
                hls_url = f"http://{local_ip}:{port}/hls/{job_id}/index.m3u8"
                self._send_json(200, {"job_id": job_id, "hls_url": hls_url})
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if parsed.path == "/api/capture/cast":
            device_type = str(body.get("device_type", "roku")).strip().lower()
            target_ip = str(body.get("target_ip") or body.get("roku_ip") or "").strip()
            firetv_mode = str(body.get("firetv_mode", "adb")).strip().lower()
            hls_url = str(body.get("hls_url", "")).strip()
            try:
                hls_url = validate_http_url(hls_url, "HLS URL")
                backends.cast_media(
                    device_type=device_type,
                    target_ip=target_ip,
                    stream_url=hls_url,
                    title="Browser Tab Cast",
                    video_format="hls",
                    firetv_mode=firetv_mode,
                )
                self._send_json(
                    200,
                    {
                        "title": "Browser Tab / Screen Cast",
                        "stream_url": hls_url,
                        "cast_url": hls_url,
                        "video_format": "hls",
                        "resolution": "Live Capture",
                        "thumbnail": "",
                        "source": "Browser Capture",
                        "proxied": False,
                        "remuxed": True,
                    },
                )
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if parsed.path in {"/api/capture/stop", "/api/stream/stop"}:
            HLS_MANAGER.stop_current()
            self._send_json(200, {"ok": True})
            return

        if parsed.path == "/api/vlc-plugin/install":
            if not self._is_loopback_client():
                self._send_json(403, {"error": "VLC plugin installation is only allowed from localhost."})
                return
            try:
                self._send_json(200, install_vlc_plugin())
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if parsed.path == "/api/formats":
            page_url = str(body.get("url", "")).strip()
            try:
                self._send_json(200, list_available_formats(page_url))
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if parsed.path == "/api/favorites/add":
            title = str(body.get("title", "")).strip()
            url = str(body.get("url", "")).strip()
            kind = str(body.get("kind", "web")).strip()
            try:
                if kind == "local":
                    p = Path(url).expanduser().resolve()
                    if not p.is_file() or p.suffix.lower() not in VIDEO_EXTENSIONS:
                        raise ValueError("Invalid local video file path.")
                    url = str(p)
                else:
                    url = validate_http_url(url)
                STATE_STORE.add_favorite(title=title or url, url=url, kind=kind)
                self._send_json(200, STATE_STORE.snapshot())
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if parsed.path == "/api/favorites/remove":
            STATE_STORE.remove_favorite(str(body.get("id", "")).strip())
            self._send_json(200, STATE_STORE.snapshot())
            return

        if parsed.path == "/api/queue/add":
            title = str(body.get("title", "")).strip()
            url = str(body.get("url", "")).strip()
            kind = str(body.get("kind", "web")).strip()
            try:
                if kind == "local":
                    p = Path(url).expanduser().resolve()
                    if not p.is_file() or p.suffix.lower() not in VIDEO_EXTENSIONS:
                        raise ValueError("Invalid local video file path.")
                    url = str(p)
                else:
                    url = validate_http_url(url)
                STATE_STORE.add_queue(title=title or url, url=url, kind=kind)
                self._send_json(200, STATE_STORE.snapshot())
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if parsed.path == "/api/queue/remove":
            STATE_STORE.remove_queue(str(body.get("id", "")).strip())
            self._send_json(200, STATE_STORE.snapshot())
            return

        if parsed.path == "/api/queue/clear":
            STATE_STORE.clear_queue()
            self._send_json(200, STATE_STORE.snapshot())
            return

        if parsed.path == "/api/queue/next":
            nxt = STATE_STORE.pop_queue()
            if not nxt:
                self._send_json(400, {"error": "Queue is empty."})
                return
            merged = dict(body)
            if nxt.get("kind") == "local":
                merged["path"] = nxt["url"]
                self._handle_local_cast(merged)
            else:
                merged["url"] = nxt["url"]
                merged["title_override"] = nxt.get("title", "")
                if nxt.get("kind") == "direct":
                    merged["extractor_mode"] = "direct"
                self._handle_extract_or_cast(merged, do_cast=True)
            return

        if parsed.path == "/api/history/clear":
            STATE_STORE.clear_history()
            self._send_json(200, STATE_STORE.snapshot())
            return

        if parsed.path == "/api/extract":
            self._handle_extract_or_cast(body, do_cast=False)
            return

        if parsed.path == "/api/cast":
            self._handle_extract_or_cast(body, do_cast=True)
            return

        if parsed.path == "/api/local/cast":
            self._handle_local_cast(body)
            return

        if parsed.path == "/api/local/folders/add":
            folder_path = str(body.get("path", "")).strip()
            label = str(body.get("label", "")).strip()
            try:
                p = Path(folder_path).expanduser().resolve()
                if not p.is_dir():
                    raise ValueError(f"Folder not found: {folder_path}")
                folders = STATE_STORE.add_media_folder(str(p), label)
                self._send_json(
                    200,
                    {
                        "folders": folders,
                        "suggested": get_suggested_media_folders(),
                        "items": STATE_STORE.get_media_library(),
                    },
                )
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if parsed.path == "/api/local/folders/remove":
            folder_path = str(body.get("path", "")).strip()
            folders = STATE_STORE.remove_media_folder(folder_path)
            self._send_json(
                200,
                {
                    "folders": folders,
                    "suggested": get_suggested_media_folders(),
                    "items": STATE_STORE.get_media_library(),
                },
            )
            return

        if parsed.path == "/api/local/scan":
            try:
                self._send_json(200, scan_media_library())
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if parsed.path == "/api/m3u/parse":
            self._handle_m3u_parse(body)
            return

        if parsed.path == "/api/keypress":
            device_type = str(body.get("device_type", "roku")).strip().lower()
            target_ip = str(body.get("target_ip") or body.get("roku_ip") or "").strip()
            firetv_mode = str(body.get("firetv_mode", "adb")).strip().lower()
            key = str(body.get("key", "")).strip()
            try:
                backends.send_remote_command(
                    device_type=device_type,
                    target_ip=target_ip,
                    key=key,
                    firetv_mode=firetv_mode,
                )
                self._send_json(200, {"ok": True})
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return

        self.send_error(404, "Not Found")

    def _handle_extract_or_cast(self, body: dict[str, Any], do_cast: bool) -> None:
        page_url = str(body.get("url", "")).strip()
        device_type = str(body.get("device_type", "roku")).strip().lower()
        target_ip = str(body.get("target_ip") or body.get("roku_ip") or "").strip()
        firetv_mode = str(body.get("firetv_mode", "adb")).strip().lower()
        extractor_mode = str(body.get("extractor_mode", "auto")).strip()
        quality_mode = str(body.get("quality_mode", "auto")).strip()
        format_id = str(body.get("format_id", "")).strip()
        native_app = bool(body.get("native_app", True))
        force_remux = bool(body.get("force_remux", False))
        use_hw_encode = bool(body.get("use_hw_encode", False))
        use_proxy = bool(body.get("use_proxy", False))
        custom_referer = str(body.get("referer", "")).strip()
        extra_headers = body.get("extra_headers") if isinstance(body.get("extra_headers"), dict) else {}
        title_override = str(body.get("title_override", "")).strip()

        try:
            # Native Roku app deep-link (YouTube, Vimeo, Tubi) when targeting Roku
            if device_type == "roku" and native_app and extractor_mode != "direct" and do_cast:
                native_info = backends.detect_native_roku_app(page_url)
                if native_info:
                    backends.launch_native_roku_app(roku_ip=target_ip, app_info=native_info)
                    STATE_STORE.add_history(
                        title=native_info["title"],
                        url=page_url,
                        kind="web",
                        device_type=device_type,
                        source=f"Roku {native_info['app_name']}",
                    )
                    self._send_json(
                        200,
                        {
                            "title": native_info["title"],
                            "stream_url": page_url,
                            "cast_url": f"roku://launch/{native_info['app_id']}?contentId={native_info['content_id']}",
                            "video_format": native_info["app_name"].lower(),
                            "resolution": f"Native {native_info['app_name']} App",
                            "thumbnail": native_info["thumbnail"],
                            "source": f"Roku {native_info['app_name']}",
                            "proxied": False,
                            "remuxed": False,
                        },
                    )
                    return

            info = extract_stream(
                page_url,
                extractor_mode=extractor_mode,
                quality_mode=quality_mode,
                format_id=format_id,
            )
            if title_override:
                info["title"] = title_override
            if extra_headers:
                info.setdefault("http_headers", {}).update(sanitize_headers(extra_headers))
            if custom_referer:
                info.setdefault("http_headers", {}).update(sanitize_headers({"Referer": custom_referer}))

            cast_url = info["stream_url"]
            video_format = info["video_format"]
            proxied = False
            remuxed = False

            needs_split_remux = bool(info.get("audio_url"))
            if do_cast and (force_remux or needs_split_remux):
                target_ip = validate_ip(target_ip)
                job_id = HLS_MANAGER.start_job(
                    video_input=info["stream_url"],
                    audio_input=info.get("audio_url"),
                    headers=info.get("http_headers"),
                    is_local=False,
                    use_hw_encode=use_hw_encode,
                )
                local_ip = get_local_ip_for_target(target_ip)
                port = self.server.server_port  # type: ignore[attr-defined]
                cast_url = f"http://{local_ip}:{port}/hls/{job_id}/index.m3u8"
                video_format = "hls"
                remuxed = True
            elif do_cast and use_proxy:
                target_ip = validate_ip(target_ip)
                stream_id = register_proxy_stream(info)
                local_ip = get_local_ip_for_target(target_ip)
                port = self.server.server_port  # type: ignore[attr-defined]
                ext = "m3u8" if video_format == "hls" else (info["ext"] or "mp4")
                cast_url = f"http://{local_ip}:{port}/proxy/{stream_id}/stream.{ext}"
                proxied = True

            if do_cast:
                backends.cast_media(
                    device_type=device_type,
                    target_ip=target_ip,
                    stream_url=cast_url,
                    title=info["title"],
                    video_format=video_format,
                    firetv_mode=firetv_mode,
                )
                STATE_STORE.add_history(
                    title=info["title"],
                    url=page_url,
                    kind="direct" if extractor_mode == "direct" else "web",
                    device_type=device_type,
                    source=info.get("source", ""),
                )

            self._send_json(
                200,
                {
                    "title": info["title"],
                    "stream_url": info["stream_url"],
                    "cast_url": cast_url,
                    "video_format": video_format,
                    "resolution": info["resolution"],
                    "thumbnail": info["thumbnail"],
                    "source": info.get("source", ""),
                    "proxied": proxied,
                    "remuxed": remuxed,
                },
            )
        except Exception as exc:
            self._send_json(400, {"error": str(exc)})

    def _handle_local_cast(self, body: dict[str, Any]) -> None:
        file_str = str(body.get("path", "")).strip()
        device_type = str(body.get("device_type", "roku")).strip().lower()
        target_ip = str(body.get("target_ip") or body.get("roku_ip") or "").strip()
        firetv_mode = str(body.get("firetv_mode", "adb")).strip().lower()
        force_remux = bool(body.get("force_remux", False))
        use_hw_encode = bool(body.get("use_hw_encode", False))
        use_subtitles = bool(body.get("use_subtitles", True))

        try:
            target_ip = validate_ip(target_ip)
            path = Path(file_str).expanduser().resolve()
            if not path.is_file() or path.suffix.lower() not in VIDEO_EXTENSIONS:
                raise ValueError("Selected file is not a supported video file.")

            local_ip = get_local_ip_for_target(target_ip)
            port = self.server.server_port  # type: ignore[attr-defined]
            sub_path = find_sidecar_subtitle(path) if use_subtitles else None
            sub_url: str | None = None
            burn_sub: Path | None = None

            if sub_path:
                if device_type == "chromecast":
                    sub_tok = register_subtitle_file(sub_path)
                    sub_url = f"http://{local_ip}:{port}/sub/{sub_tok}/sub.vtt"
                else:
                    # Burn subtitles into HLS for Roku / Apple TV / Fire TV
                    burn_sub = sub_path

            needs_remux = force_remux or bool(burn_sub) or (path.suffix.lower() not in DIRECT_ROKU_EXTENSIONS)

            if needs_remux:
                job_id = HLS_MANAGER.start_job(
                    video_input=str(path),
                    is_local=True,
                    use_hw_encode=use_hw_encode,
                    burn_subtitle_path=burn_sub,
                )
                cast_url = f"http://{local_ip}:{port}/hls/{job_id}/index.m3u8"
                video_format = "hls"
            else:
                token = register_local_file(path)
                safe_name = urllib.parse.quote(path.name)
                cast_url = f"http://{local_ip}:{port}/local/{token}/{safe_name}"
                video_format = "mp4"

            backends.cast_media(
                device_type=device_type,
                target_ip=target_ip,
                stream_url=cast_url,
                title=path.stem,
                video_format=video_format,
                firetv_mode=firetv_mode,
                subtitle_url=sub_url,
            )
            STATE_STORE.add_history(
                title=path.name,
                url=str(path),
                kind="local",
                device_type=device_type,
                source="Local File",
            )

            self._send_json(
                200,
                {
                    "title": path.name,
                    "stream_url": str(path),
                    "cast_url": cast_url,
                    "video_format": video_format,
                    "resolution": "Local File",
                    "thumbnail": "",
                    "source": "Local File",
                    "proxied": False,
                    "remuxed": needs_remux,
                },
            )
        except Exception as exc:
            self._send_json(400, {"error": str(exc)})

    def _handle_m3u_parse(self, body: dict[str, Any]) -> None:
        url = str(body.get("url", "")).strip()
        content = str(body.get("content", ""))
        try:
            if url:
                parsed = urllib.parse.urlparse(url)
                if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                    raise ValueError("Please enter a valid http:// or https:// M3U playlist URL.")
                req = urllib.request.Request(url, headers={"User-Agent": f"UniversalLANCaster/{APP_VERSION}"})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    content = resp.read(10_485_760).decode("utf-8", errors="ignore")
            if not content.strip():
                raise ValueError("Playlist content is empty.")
            channels = parse_m3u_playlist(content)
            self._send_json(200, {"channels": channels})
        except Exception as exc:
            self._send_json(400, {"error": str(exc)})

    def _handle_local_stream(self, token: str, head_only: bool = False) -> None:
        with REGISTRY_LOCK:
            path = LOCAL_FILES.get(token)
        if not path or not path.is_file():
            self.send_error(404, "Local file not found or expired")
            return

        file_size = path.stat().st_size
        ctype = mimetypes.guess_type(str(path))[0] or "video/mp4"
        range_hdr = self.headers.get("Range")

        start = 0
        end = file_size - 1
        status = 200

        if range_hdr and range_hdr.startswith("bytes="):
            spec = range_hdr[len("bytes=") :].split(",")[0].strip()
            parts = spec.split("-", 1)
            try:
                if parts[0]:
                    start = int(parts[0])
                if len(parts) > 1 and parts[1]:
                    end = min(int(parts[1]), file_size - 1)
                if start < 0 or start >= file_size or start > end:
                    self.send_error(416, "Requested Range Not Satisfiable")
                    return
                status = 206
            except ValueError:
                pass

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.end_headers()

        if head_only:
            return

        with path.open("rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(65536, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    break
                remaining -= len(chunk)

    def _handle_subtitle_file(self, token: str, head_only: bool = False) -> None:
        with REGISTRY_LOCK:
            data = SUBTITLE_FILES.get(token)
        if data is None:
            self.send_error(404, "Subtitle not found or expired")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/vtt; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if not head_only:
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _handle_hls_file(self, job_id: str, filename: str, head_only: bool = False) -> None:
        target = HLS_MANAGER.get_file(job_id, filename)
        if not target:
            self.send_error(404, "HLS segment or playlist not found")
            return
        data = target.read_bytes()
        ctype = "application/vnd.apple.mpegurl" if filename.endswith(".m3u8") else "video/mp2t"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if not head_only:
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _handle_proxy(self, stream_id: str, head_only: bool = False) -> None:
        with REGISTRY_LOCK:
            entry = PROXY_STREAMS.get(stream_id)
        if not entry:
            self.send_error(404, "Proxied stream not found or expired")
            return

        upstream_headers = sanitize_headers(entry.get("headers"))
        range_header = self.headers.get("Range")
        if range_header and "\r" not in range_header and "\n" not in range_header:
            upstream_headers["Range"] = range_header

        req = urllib.request.Request(
            entry["url"],
            headers=upstream_headers,
            method="HEAD" if head_only else "GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as upstream:
                self.send_response(upstream.status)
                for header_name in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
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
        description="Local web UI to extract and cast video streams to Roku, Chromecast, Apple TV, and Fire TV."
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Interface to bind to (default: 0.0.0.0 so Roku can reach local streams/proxy).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8088,
        help="Port for the local web interface (default: 8088).",
    )
    parser.add_argument(
        "--allow-lan-ui",
        action="store_true",
        help="Allow other devices on your LAN (e.g. Phone Remote) to access the web UI and control API.",
    )
    parser.add_argument(
        "--pin",
        default="",
        help="Optional 4-digit PIN to protect LAN UI access (auto-generated when --allow-lan-ui is set without --pin).",
    )
    args = parser.parse_args()

    global ALLOW_LAN_UI, LAN_PIN
    ALLOW_LAN_UI = bool(args.allow_lan_ui)
    if args.pin.strip():
        LAN_PIN = args.pin.strip()
    elif ALLOW_LAN_UI:
        LAN_PIN = f"{secrets.randbelow(10000):04d}"

    server = ThreadingHTTPServer((args.host, args.port), RokuCasterHandler)
    print(f"Universal LAN Stream Caster v{APP_VERSION} (Build {BUILD_NUMBER}) running at http://localhost:{args.port}")
    if ALLOW_LAN_UI:
        lan_ip = get_primary_lan_ip()
        print(f"Phone Remote enabled at http://{lan_ip}:{args.port} (PIN: {LAN_PIN})")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        HLS_MANAGER.stop_current()
        server.server_close()


if __name__ == "__main__":
    main()
