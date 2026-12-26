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
import ssl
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
from hls_manager import (
    HEADER_NAME_RE,
    SAFE_MEDIA_HEADERS,
    HlsRemuxManager,
    detect_hw_encoder,
    probe_media_codecs,
    sanitize_headers,
    validate_http_url,
)
from state_store import StateStore

STATE_STORE = StateStore()

APP_VERSION = "2.5.0"
BUILD_NUMBER = "2026.12.26.1"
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
AUTH_LOCK = threading.Lock()
AUTH_TOKENS: set[str] = set()
AUTH_TOKEN_EXPIRY: dict[str, float] = {}  # token -> monotonic expiry timestamp
AUTH_TOKEN_TTL_SECONDS = 86400.0
MAX_AUTH_TOKENS = 50
PIN_FAILURES: dict[str, tuple[int, float]] = {}  # client_ip -> (fail_count, locked_until)
MAX_PIN_FAILURE_ENTRIES = 256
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


def build_mobile_project_zip_bytes(folder_name: str) -> bytes:
    """Package android-app/ or ios-app/ into an in-memory .zip archive."""
    if folder_name not in {"android-app", "ios-app"}:
        raise ValueError(f"Unsupported mobile project folder: {folder_name!r}")
    src_dir = (Path(__file__).resolve().parent / folder_name).resolve()
    if not src_dir.is_dir():
        raise FileNotFoundError(f"Bundled {folder_name} folder not found at {src_dir}")
    skip_dirs = {"build", ".gradle", ".idea", ".build", "DerivedData"}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(src_dir.rglob("*")):
            if file_path.is_symlink() or not file_path.is_file():
                continue
            rel_parts = file_path.relative_to(src_dir).parts
            if any(part.startswith(".") or part in skip_dirs for part in rel_parts):
                continue
            rel = f"{folder_name}/" + "/".join(rel_parts)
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


ALLOW_LAN_UI = False
HTTPS_PORT: int = 0


def ensure_self_signed_cert(cert_dir: Path, lan_ip: str) -> tuple[Path, Path]:
    """Generate (or reuse) a self-signed TLS cert with localhost + LAN IP SANs via openssl."""
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path = cert_dir / "cert.pem"
    key_path = cert_dir / "key.pem"
    ip_stamp = cert_dir / "san_ip.txt"

    if cert_path.is_file() and key_path.is_file():
        try:
            if ip_stamp.is_file() and ip_stamp.read_text(encoding="utf-8").strip() == lan_ip:
                return cert_path, key_path
        except OSError:
            pass

    openssl_bin = shutil.which("openssl")
    if not openssl_bin:
        raise RuntimeError(
            "openssl is required to generate a self-signed HTTPS certificate. "
            "Install openssl or provide --tls-cert and --tls-key."
        )

    sans = ["DNS:localhost", "IP:127.0.0.1", "IP:::1"]
    try:
        parsed_lan = ipaddress.ip_address(lan_ip)
        if str(parsed_lan) not in {"127.0.0.1", "::1"}:
            sans.append(f"IP:{parsed_lan}")
    except ValueError:
        pass

    proc = subprocess.run(
        [
            openssl_bin,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-keyout",
            str(key_path),
            "-out",
            str(cert_path),
            "-days",
            "365",
            "-nodes",
            "-subj",
            "/CN=Universal-LAN-Stream-Caster",
            "-addext",
            "subjectAltName=" + ",".join(sans),
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"openssl failed to generate certificate: {proc.stderr.strip()}")
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    ip_stamp.write_text(lan_ip, encoding="utf-8")
    return cert_path, key_path


def create_https_server(
    host: str,
    https_port: int,
    media_http_port: int,
    cert_path: Path,
    key_path: Path,
) -> ThreadingHTTPServer:
    """Create a TLS 1.2+ ThreadingHTTPServer for encrypted Phone Remote / UI access."""
    https_server = ThreadingHTTPServer((host, https_port), RokuCasterHandler)
    https_server.media_http_port = media_http_port  # type: ignore[attr-defined]
    https_server.is_https = True  # type: ignore[attr-defined]
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    https_server.socket = ctx.wrap_socket(https_server.socket, server_side=True)
    return https_server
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
    ip = backends.validate_lan_ip(ip, "Roku IP")
    info = {"ip": ip, "name": f"Roku ({ip})", "model": ""}
    url = f"http://{ip}:{ROKU_ECP_PORT}/query/device-info"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            xml_data = resp.read(backends.MAX_DISCOVERY_XML_BYTES)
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
            candidate_ip = loc_match.group(1).strip() if loc_match else (addr[0] if addr and addr[0] else "")
            if candidate_ip:
                try:
                    found_ips.add(backends.validate_lan_ip(candidate_ip, "Roku IP"))
                except ValueError:
                    pass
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
            "--",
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
            [sl_bin, "--stream-url", "--", page_url, "best"],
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
            raw_logo = logo_m.group(1).strip() if logo_m else ""
            safe_logo = raw_logo if raw_logo.lower().startswith(("http://", "https://")) else ""
            current_meta = {
                "name": name or "Untitled Channel",
                "group": group_m.group(1).strip() if group_m else "",
                "logo": safe_logo,
            }
        elif not line.startswith("#"):
            if line.lower().startswith(("http://", "https://")):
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

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/manifest+json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}

def load_index_html() -> bytes:
    return (STATIC_DIR / "index.html").read_bytes()



# ---------------------------------------------------------------------------
# HTTP Request Handler
# ---------------------------------------------------------------------------

class RokuCasterHandler(BaseHTTPRequestHandler):
    server_version = f"UniversalLANCaster/{APP_VERSION}"

    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write(f"[{self.log_date_time_string()}] {self.address_string()} - {format % args}\n")

    def _media_http_port(self) -> int:
        return int(getattr(self.server, "media_http_port", self.server.server_port))  # type: ignore[attr-defined]

    def _is_https_request(self) -> bool:
        return bool(getattr(self.server, "is_https", False))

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
        if not morsel or not morsel.value:
            return False
        token = morsel.value
        with AUTH_LOCK:
            if token not in AUTH_TOKENS:
                return False
            exp = AUTH_TOKEN_EXPIRY.get(token)
            if exp is not None and exp <= time.monotonic():
                AUTH_TOKEN_EXPIRY.pop(token, None)
                AUTH_TOKENS.discard(token)
                return False
            return True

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
            body = load_index_html()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path.startswith("/static/"):
            if not self._require_control_access(allow_unauthed_html=True):
                return
            filename = parsed.path[len("/static/"):]
            if not filename or "/" in filename or "\\" in filename or ".." in filename:
                self.send_error(404, "Not Found")
                return
            target = (STATIC_DIR / filename).resolve()
            if target.parent != STATIC_DIR.resolve() or not target.is_file():
                self.send_error(404, "Not Found")
                return
            ctype = STATIC_MIME_TYPES.get(target.suffix.lower())
            if not ctype:
                self.send_error(404, "Not Found")
                return
            body = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("X-Content-Type-Options", "nosniff")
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

        if parsed.path in {"/api/android-app/download", "/api/ios-app/download"}:
            folder_name = "android-app" if parsed.path == "/api/android-app/download" else "ios-app"
            zip_name = f"universal-lan-stream-caster-{folder_name}.zip"
            try:
                zip_bytes = build_mobile_project_zip_bytes(folder_name)
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
                return
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{zip_name}"')
            self.send_header("Content-Length", str(len(zip_bytes)))
            self.end_headers()
            self.wfile.write(zip_bytes)
            return

        if parsed.path == "/api/status":
            self._send_json(200, HLS_MANAGER.status())
            return

        if parsed.path == "/api/state":
            self._send_json(200, STATE_STORE.snapshot())
            return

        if parsed.path == "/api/phone-remote":
            lan_ip = get_primary_lan_ip()
            if HTTPS_PORT:
                lan_url = f"https://{lan_ip}:{HTTPS_PORT}"
            else:
                port = self._media_http_port()
                lan_url = f"http://{lan_ip}:{port}"
            self._send_json(
                200,
                {
                    "lan_url": lan_url,
                    "https_enabled": bool(HTTPS_PORT),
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
            dir_arg = (qs.get("dir") or qs.get("path") or [""])[0]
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
        if parsed.path.startswith("/sub/"):
            token = parsed.path[len("/sub/") :].split("/")[0]
            self._handle_subtitle_file(token, head_only=True)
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
            with AUTH_LOCK:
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
                already_locked_wait: int | None = None
                locked = False
                with AUTH_LOCK:
                    now = time.monotonic()
                    fails, locked_until = PIN_FAILURES.get(client_ip, (0, 0.0))
                    if locked_until > now:
                        already_locked_wait = int(locked_until - now) + 1
                    else:
                        if client_ip not in PIN_FAILURES and len(PIN_FAILURES) >= MAX_PIN_FAILURE_ENTRIES:
                            stale = [ip for ip, (_, lu) in PIN_FAILURES.items() if lu and lu <= now]
                            for ip in stale:
                                PIN_FAILURES.pop(ip, None)
                            if len(PIN_FAILURES) >= MAX_PIN_FAILURE_ENTRIES:
                                PIN_FAILURES.pop(next(iter(PIN_FAILURES)), None)
                        fails += 1
                        if fails >= PIN_MAX_ATTEMPTS:
                            PIN_FAILURES[client_ip] = (0, now + PIN_LOCKOUT_SECONDS)
                            locked = True
                        else:
                            PIN_FAILURES[client_ip] = (fails, 0.0)
                if already_locked_wait is not None:
                    self._send_json(
                        429,
                        {"error": f"Too many failed PIN attempts. Try again in {already_locked_wait}s."},
                    )
                elif locked:
                    self._send_json(429, {"error": f"Too many failed attempts. Locked for {int(PIN_LOCKOUT_SECONDS)}s."})
                else:
                    self._send_json(401, {"error": "Incorrect PIN."})
                return
            with AUTH_LOCK:
                PIN_FAILURES.pop(client_ip, None)
                now = time.monotonic()
                expired = [t for t, exp in AUTH_TOKEN_EXPIRY.items() if exp <= now]
                for t in expired:
                    AUTH_TOKEN_EXPIRY.pop(t, None)
                    AUTH_TOKENS.discard(t)
                for t in list(AUTH_TOKEN_EXPIRY):
                    if t not in AUTH_TOKENS:
                        AUTH_TOKEN_EXPIRY.pop(t, None)
                while len(AUTH_TOKENS) >= MAX_AUTH_TOKENS and AUTH_TOKEN_EXPIRY:
                    oldest = next(iter(AUTH_TOKEN_EXPIRY))
                    AUTH_TOKEN_EXPIRY.pop(oldest, None)
                    AUTH_TOKENS.discard(oldest)
                if len(AUTH_TOKENS) >= MAX_AUTH_TOKENS:
                    AUTH_TOKENS.pop()
                token = secrets.token_urlsafe(24)
                AUTH_TOKENS.add(token)
                AUTH_TOKEN_EXPIRY[token] = now + AUTH_TOKEN_TTL_SECONDS
            payload = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            cookie_attrs = "HttpOnly; SameSite=Lax; Path=/"
            if self._is_https_request():
                cookie_attrs = "HttpOnly; SameSite=Lax; Secure; Path=/"
            self.send_header("Set-Cookie", f"caster_auth={token}; {cookie_attrs}")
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
            try:
                length = int(self.headers.get("Content-Length", "0") or "0")
            except ValueError:
                self._send_json(400, {"error": "Invalid Content-Length header."})
                return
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
                port = self._media_http_port()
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

        if parsed.path == "/api/roku/launch":
            target_ip = str(body.get("target_ip") or body.get("roku_ip") or "").strip()
            app_key = str(body.get("app", "")).strip().lower()
            try:
                app = backends.launch_roku_shortcut(target_ip, app_key)
                self._send_json(200, {"ok": True, "app": app["name"]})
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if parsed.path == "/api/roku/text":
            target_ip = str(body.get("target_ip") or body.get("roku_ip") or "").strip()
            text = str(body.get("text", ""))
            try:
                sent = backends.send_roku_text(target_ip, text)
                self._send_json(200, {"ok": True, "sent": sent})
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
                port = self._media_http_port()
                cast_url = f"http://{local_ip}:{port}/hls/{job_id}/index.m3u8"
                video_format = "hls"
                remuxed = True
            elif do_cast and use_proxy:
                target_ip = validate_ip(target_ip)
                stream_id = register_proxy_stream(info)
                local_ip = get_local_ip_for_target(target_ip)
                port = self._media_http_port()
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
            port = self._media_http_port()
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
            if file_size == 0:
                self.send_error(416, "Requested Range Not Satisfiable")
                return
            spec = range_hdr[len("bytes=") :].split(",")[0].strip()
            parts = spec.split("-", 1)
            try:
                if len(parts) == 2 and not parts[0] and parts[1]:
                    # Suffix byte range: bytes=-N (last N bytes)
                    suffix_len = int(parts[1])
                    if suffix_len <= 0:
                        self.send_error(416, "Requested Range Not Satisfiable")
                        return
                    start = max(0, file_size - suffix_len)
                    end = file_size - 1
                else:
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

        length = 0 if file_size == 0 else (end - start + 1)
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
    parser.add_argument(
        "--https",
        action="store_true",
        help="Also serve the UI & Phone Remote over self-signed HTTPS (keeps HTTP port for TV media streams).",
    )
    parser.add_argument(
        "--https-port",
        type=int,
        default=8443,
        help="Port for the optional HTTPS Phone Remote listener (default: 8443).",
    )
    parser.add_argument(
        "--tls-cert",
        default="",
        help="Optional path to a custom TLS certificate PEM file (used with --https).",
    )
    parser.add_argument(
        "--tls-key",
        default="",
        help="Optional path to a custom TLS private key PEM file (used with --https).",
    )
    args = parser.parse_args()

    global ALLOW_LAN_UI, LAN_PIN, HTTPS_PORT
    ALLOW_LAN_UI = bool(args.allow_lan_ui)
    if args.pin.strip():
        LAN_PIN = args.pin.strip()
    elif ALLOW_LAN_UI:
        LAN_PIN = f"{secrets.randbelow(10000):04d}"

    server = ThreadingHTTPServer((args.host, args.port), RokuCasterHandler)
    lan_ip = get_primary_lan_ip()
    https_server: ThreadingHTTPServer | None = None
    https_thread: threading.Thread | None = None

    if args.https:
        if args.tls_cert and args.tls_key:
            cert_path = Path(args.tls_cert).expanduser().resolve()
            key_path = Path(args.tls_key).expanduser().resolve()
        else:
            tls_dir = Path.home() / ".config" / "universal-lan-caster" / "tls"
            cert_path, key_path = ensure_self_signed_cert(tls_dir, lan_ip)
        https_server = create_https_server(
            host=args.host,
            https_port=args.https_port,
            media_http_port=args.port,
            cert_path=cert_path,
            key_path=key_path,
        )
        HTTPS_PORT = args.https_port
        https_thread = threading.Thread(target=https_server.serve_forever, daemon=True)
        https_thread.start()

    print(f"Universal LAN Stream Caster v{APP_VERSION} (Build {BUILD_NUMBER}) running at http://localhost:{args.port}")
    if HTTPS_PORT:
        print(f"HTTPS UI listener active at https://localhost:{HTTPS_PORT} (self-signed TLS 1.2+)")
    if ALLOW_LAN_UI:
        scheme = "https" if HTTPS_PORT else "http"
        remote_port = HTTPS_PORT or args.port
        print(f"Phone Remote enabled at {scheme}://{lan_ip}:{remote_port} (PIN: {LAN_PIN})")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        HLS_MANAGER.stop_current()
        if https_server is not None:
            https_server.shutdown()
            https_server.server_close()
        server.server_close()


if __name__ == "__main__":
    main()
