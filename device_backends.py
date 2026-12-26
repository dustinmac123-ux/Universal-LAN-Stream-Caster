#!/usr/bin/env python3
"""
Multi-device casting backends for Universal LAN Stream Caster:
- Roku (SSDP + ECP)
- Chromecast / Google TV (pychromecast)
- Apple TV / AirPlay (pyatv)
- Fire TV Stick (ADB over Wi-Fi + UPnP/DLNA MediaRenderer)
"""

from __future__ import annotations

import asyncio
import html
import ipaddress
import re
import shlex
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any

ROKU_ECP_PORT = 8060
PLAY_ON_ROKU_APP_ID = "15985"
ROKU_NATIVE_APPS = {
    "youtube": "837",
    "vimeo": "13842",
    "tubi": "41468",
}
ROKU_SHORTCUT_APPS = {
    "netflix": {"app_id": "12", "name": "Netflix"},
    "youtube": {"app_id": "837", "name": "YouTube"},
    "disneyplus": {"app_id": "291097", "name": "Disney+"},
    "tubi": {"app_id": "41468", "name": "Tubi"},
}

ALLOWED_DEVICE_TYPES = {"roku", "chromecast", "appletv", "firetv"}
ALLOWED_REMOTE_KEYS = {
    "Power",
    "Play",
    "Rev",
    "Fwd",
    "InstantReplay",
    "Info",
    "Search",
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
    "Backspace",
    "Enter",
}

# Cache discovered DLNA control URLs by IP (ip -> avtransport_control_url)
DLNA_CONTROL_URLS: dict[str, str] = {}
# Cache discovered Chromecast ports by IP (ip -> port)
CHROMECAST_PORTS: dict[str, int] = {}
MAX_DISCOVERY_XML_BYTES = 524_288


def validate_lan_ip(ip_str: str, label: str = "Device IP") -> str:
    ip_str = (ip_str or "").strip()
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError as exc:
        raise ValueError(f"Invalid {label}: {ip_str!r}") from exc
    if not (addr.is_private or addr.is_loopback or addr.is_link_local):
        raise ValueError(f"{label} must be a local/private network address, got: {ip_str!r}")
    return ip_str


def validate_lan_http_url(url_str: str, label: str = "Device URL") -> str:
    url_str = (url_str or "").strip()
    parsed = urllib.parse.urlparse(url_str)
    if (
        parsed.scheme != "http"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError(f"{label} must be a valid http:// LAN URL, got: {url_str!r}")
    _ = parsed.port
    validate_lan_ip(parsed.hostname, label)
    return url_str


def get_device_capabilities() -> dict[str, bool]:
    has_chromecast = False
    try:
        import pychromecast  # noqa: F401
        has_chromecast = True
    except ImportError:
        pass

    has_pyatv = False
    try:
        import pyatv  # noqa: F401
        has_pyatv = True
    except ImportError:
        pass

    return {
        "roku": True,
        "chromecast": has_chromecast,
        "appletv": has_pyatv,
        "firetv_adb": bool(shutil.which("adb")),
        "firetv_dlna": True,
    }


def _mime_for_format(video_format: str) -> str:
    fmt = (video_format or "").lower()
    if fmt == "hls":
        return "application/x-mpegurl"
    if fmt == "dash":
        return "application/dash+xml"
    if fmt == "mkv":
        return "video/x-matroska"
    return "video/mp4"


# ---------------------------------------------------------------------------
# 1. ROKU (SSDP + ECP)
# ---------------------------------------------------------------------------

def _query_roku_device_info(ip: str, timeout: float = 2.0) -> dict[str, Any]:
    ip = validate_lan_ip(ip, "Roku IP")
    info: dict[str, Any] = {"ip": ip, "name": f"Roku ({ip})", "model": "", "type": "roku"}
    url = f"http://{ip}:{ROKU_ECP_PORT}/query/device-info"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            xml_data = resp.read(MAX_DISCOVERY_XML_BYTES)
        root = ET.fromstring(xml_data)
        user_name = (root.findtext("user-device-name") or "").strip()
        friendly_name = (root.findtext("friendly-device-name") or "").strip()
        model_name = (root.findtext("model-name") or "").strip()
        if user_name or friendly_name or model_name:
            info["name"] = user_name or friendly_name or model_name
        if model_name:
            info["model"] = model_name
    except Exception:
        pass
    return info


def discover_rokus(timeout: float = 2.5) -> list[dict[str, Any]]:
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
                    found_ips.add(validate_lan_ip(candidate_ip, "Roku IP"))
                except ValueError:
                    pass
    except OSError:
        pass
    finally:
        sock.close()

    return [_query_roku_device_info(ip) for ip in sorted(found_ips)]


def detect_native_roku_app(page_url: str) -> dict[str, str] | None:
    parsed = urllib.parse.urlparse(page_url.strip())
    host = (parsed.hostname or "").lower()
    if host.startswith("www.") or host.startswith("m."):
        host = host.split(".", 1)[1]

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
    roku_ip = validate_lan_ip(roku_ip, "Roku IP")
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
    _roku_post(roku_ip, f"/launch/{app_info['app_id']}?{urllib.parse.urlencode(params)}")


def launch_roku_shortcut(roku_ip: str, app_key: str) -> dict[str, str]:
    key = (app_key or "").strip().lower()
    app = ROKU_SHORTCUT_APPS.get(key)
    if not app:
        raise ValueError(f"Unsupported Roku channel shortcut: {app_key!r}")
    _roku_post(roku_ip, f"/launch/{app['app_id']}")
    return app


def send_roku_text(roku_ip: str, text: str) -> int:
    """Send literal characters to a Roku on-screen keyboard via ECP Lit_ keypresses."""
    roku_ip = validate_lan_ip(roku_ip, "Roku IP")
    if not text or len(text) > 200:
        raise ValueError("Text must be between 1 and 200 characters.")
    sent = 0
    for ch in text:
        if ch in ("\r", "\n"):
            continue
        encoded = urllib.parse.quote(ch, safe="")
        _roku_post(roku_ip, f"/keypress/Lit_{encoded}")
        sent += 1
    return sent


def _cast_roku(ip: str, stream_url: str, title: str, video_format: str) -> None:
    params = urllib.parse.urlencode(
        {
            "t": "v",
            "u": stream_url,
            "k": "(null)",
            "videoName": title[:120],
            "videoFormat": video_format,
        }
    )
    try:
        _roku_post(ip, f"/input/{PLAY_ON_ROKU_APP_ID}?{params}")
        return
    except RuntimeError as ecp_err:
        # Modern Roku OS (14/15/16+) removed/restricted /input/15985 (Play On Roku).
        # Automatically fall back to AirPlay if the Roku TV has AirPlay enabled!
        try:
            _cast_appletv(ip, stream_url)
            return
        except Exception as airplay_err:
            raise RuntimeError(
                f"Roku ECP Play-On-Roku failed ({ecp_err}) and AirPlay fallback failed ({airplay_err}). "
                "On Roku OS 14–16, enable AirPlay on your TV: Settings -> Apple AirPlay and HomeKit -> "
                "AirPlay: On (set Require Code to Off), then try again."
            ) from ecp_err


def _remote_roku(ip: str, key: str) -> None:
    _roku_post(ip, f"/keypress/{urllib.parse.quote(key)}")


# ---------------------------------------------------------------------------
# 2. CHROMECAST / GOOGLE TV (pychromecast)
# ---------------------------------------------------------------------------

def discover_chromecasts(timeout: float = 3.5) -> list[dict[str, Any]]:
    try:
        import pychromecast  # type: ignore
    except ImportError as exc:
        raise RuntimeError("pychromecast is not installed. Run `pip install pychromecast`.") from exc

    casts, browser = pychromecast.get_chromecasts(timeout=timeout)
    devices: list[dict[str, Any]] = []
    try:
        for cast in casts:
            ci = cast.cast_info
            ip = str(ci.host)
            port = int(ci.port or 8009)
            CHROMECAST_PORTS[ip] = port
            devices.append(
                {
                    "ip": ip,
                    "port": port,
                    "name": ci.friendly_name or f"Chromecast ({ip})",
                    "model": ci.model_name or "Chromecast",
                    "type": "chromecast",
                }
            )
    finally:
        try:
            browser.stop_discovery()
        except Exception:
            pass
    return devices


def _connect_chromecast(ip: str, port: int | None = None) -> Any:
    try:
        import pychromecast  # type: ignore
    except ImportError as exc:
        raise RuntimeError("pychromecast is not installed. Run `pip install pychromecast`.") from exc

    ip = validate_lan_ip(ip, "Chromecast IP")
    cast_port = port or CHROMECAST_PORTS.get(ip, 8009)
    cast = pychromecast.get_chromecast_from_host((ip, cast_port, None, None, None))
    cast.wait(timeout=8)
    return cast


def _cast_chromecast(
    ip: str,
    stream_url: str,
    title: str,
    video_format: str,
    subtitle_url: str | None = None,
) -> None:
    cast = _connect_chromecast(ip)
    try:
        mc = cast.media_controller
        kwargs: dict[str, Any] = {"title": title[:120]}
        if subtitle_url:
            kwargs["subtitles"] = subtitle_url
            kwargs["subtitles_lang"] = "en-US"
            kwargs["subtitles_mime"] = "text/vtt"
        mc.play_media(stream_url, _mime_for_format(video_format), **kwargs)
        mc.block_until_active(timeout=8)
        mc.play()
    finally:
        try:
            cast.disconnect(timeout=2)
        except Exception:
            pass


def _remote_chromecast(ip: str, key: str) -> None:
    cast = _connect_chromecast(ip)
    try:
        mc = cast.media_controller
        mc.update_status()
        if key == "Play":
            if mc.status and mc.status.player_is_playing:
                mc.pause()
            else:
                mc.play()
        elif key in {"Home", "Back"}:
            cast.quit_app()
        elif key == "Rev":
            pos = (mc.status.current_time or 0) if mc.status else 0
            mc.seek(max(0, pos - 15))
        elif key == "Fwd":
            pos = (mc.status.current_time or 0) if mc.status else 0
            mc.seek(pos + 15)
        elif key == "VolumeUp":
            cast.volume_up(0.1)
        elif key == "VolumeDown":
            cast.volume_down(0.1)
        elif key == "VolumeMute":
            muted = bool(cast.status and cast.status.volume_muted)
            cast.set_volume_muted(not muted)
    finally:
        try:
            cast.disconnect(timeout=2)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 3. APPLE TV / AIRPLAY (pyatv)
# ---------------------------------------------------------------------------

def _run_async(coro: Any) -> Any:
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def discover_appletvs(timeout: float = 3.0) -> list[dict[str, Any]]:
    try:
        import pyatv  # type: ignore
    except ImportError as exc:
        raise RuntimeError("pyatv is not installed. Run `pip install pyatv`.") from exc

    async def _scan() -> list[dict[str, Any]]:
        atvs = await pyatv.scan(asyncio.get_running_loop(), timeout=timeout)
        result: list[dict[str, Any]] = []
        for conf in atvs:
            result.append(
                {
                    "ip": str(conf.address),
                    "name": conf.name or f"Apple TV ({conf.address})",
                    "model": str(conf.device_info.model_str or "Apple TV"),
                    "type": "appletv",
                }
            )
        return result

    return _run_async(_scan())


def _cast_appletv(ip: str, stream_url: str) -> None:
    try:
        import pyatv  # type: ignore
    except ImportError as exc:
        raise RuntimeError("pyatv is not installed. Run `pip install pyatv`.") from exc

    ip = validate_lan_ip(ip, "Apple TV IP")

    async def _play() -> None:
        loop = asyncio.get_running_loop()
        atvs = await pyatv.scan(loop, hosts=[ip], timeout=4)
        if not atvs:
            raise RuntimeError(
                f"Could not find an AirPlay / Apple TV device at {ip}. "
                "Verify the IP and make sure AirPlay is enabled."
            )
        atv = await pyatv.connect(atvs[0], loop)
        try:
            await atv.stream.play_url(stream_url)
        except Exception as exc:
            raise RuntimeError(
                f"Apple TV AirPlay error: {exc}. "
                "Tip: On Apple TV go to Settings -> AirPlay and HomeKit -> Allow Access -> 'Anyone on the Same Network'."
            ) from exc
        finally:
            atv.close()

    _run_async(_play())


def _remote_appletv(ip: str, key: str) -> None:
    try:
        import pyatv  # type: ignore
    except ImportError as exc:
        raise RuntimeError("pyatv is not installed. Run `pip install pyatv`.") from exc

    ip = validate_lan_ip(ip, "Apple TV IP")

    async def _cmd() -> None:
        loop = asyncio.get_running_loop()
        atvs = await pyatv.scan(loop, hosts=[ip], timeout=4)
        if not atvs:
            raise RuntimeError(f"Could not find Apple TV at {ip}.")
        atv = await pyatv.connect(atvs[0], loop)
        try:
            rc = atv.remote_control
            if key == "Play":
                await rc.play_pause()
            elif key == "Rev":
                await rc.skip_backward()
            elif key == "Fwd":
                await rc.skip_forward()
            elif key == "Back":
                await rc.menu()
            elif key == "Home":
                await rc.home()
            elif key == "Up":
                await rc.up()
            elif key == "Down":
                await rc.down()
            elif key == "Left":
                await rc.left()
            elif key == "Right":
                await rc.right()
            elif key == "Select":
                await rc.select()
            elif key == "VolumeUp":
                await atv.audio.volume_up()
            elif key == "VolumeDown":
                await atv.audio.volume_down()
            elif key == "VolumeMute":
                await atv.audio.set_volume(0)
            elif key == "Power":
                await atv.power.turn_off()
        finally:
            atv.close()

    _run_async(_cmd())


# ---------------------------------------------------------------------------
# 4. FIRE TV STICK (ADB over Wi-Fi + UPnP/DLNA MediaRenderer)
# ---------------------------------------------------------------------------

def _parse_dlna_device(location_url: str, timeout: float = 2.0) -> dict[str, Any] | None:
    try:
        location_url = validate_lan_http_url(location_url, "DLNA LOCATION URL")
        with urllib.request.urlopen(location_url, timeout=timeout) as resp:
            xml_data = resp.read(MAX_DISCOVERY_XML_BYTES)
        root = ET.fromstring(xml_data)
        # Strip XML namespaces for straightforward parsing
        for elem in root.iter():
            if "}" in elem.tag:
                elem.tag = elem.tag.split("}", 1)[1]

        friendly = (root.findtext(".//friendlyName") or "").strip()
        model = (root.findtext(".//modelName") or "DLNA Renderer").strip()
        control_url = ""
        for svc in root.findall(".//service"):
            stype = (svc.findtext("serviceType") or "").strip()
            if "AVTransport" in stype:
                raw_ctrl = (svc.findtext("controlURL") or "").strip()
                if raw_ctrl:
                    control_url = validate_lan_http_url(
                        urllib.parse.urljoin(location_url, raw_ctrl),
                        "DLNA controlURL",
                    )
                    break
        if not control_url:
            return None

        parsed = urllib.parse.urlparse(location_url)
        ip = validate_lan_ip(parsed.hostname or "", "DLNA Device IP")
        DLNA_CONTROL_URLS[ip] = control_url
        return {
            "ip": ip,
            "name": friendly or f"DLNA Device ({ip})",
            "model": f"{model} [DLNA]",
            "mode": "dlna",
            "control_url": control_url,
            "type": "firetv",
        }
    except Exception:
        return None


def discover_firetv_and_dlna(timeout: float = 2.5) -> list[dict[str, Any]]:
    devices: list[dict[str, Any]] = []
    seen_ips: set[str] = set()

    # 1. Check already-connected ADB Wi-Fi devices (e.g. Fire TV Stick)
    adb_bin = shutil.which("adb")
    if adb_bin:
        try:
            proc = subprocess.run([adb_bin, "devices", "-l"], capture_output=True, text=True, timeout=4)
            for line in proc.stdout.splitlines()[1:]:
                m = re.match(r"^(\d+\.\d+\.\d+\.\d+):5555\s+device\b(.*)$", line.strip())
                if m:
                    ip, rest = m.group(1), m.group(2)
                    model_m = re.search(r"model:(\S+)", rest)
                    model = model_m.group(1).replace("_", " ") if model_m else "Fire TV / Android TV"
                    seen_ips.add(ip)
                    devices.append(
                        {
                            "ip": ip,
                            "name": f"{model} ({ip})",
                            "model": "ADB Wi-Fi",
                            "mode": "adb",
                            "type": "firetv",
                        }
                    )
        except Exception:
            pass

    # 2. SSDP scan for UPnP / DLNA MediaRenderer (Kodi, AirScreen, Smart TVs, etc.)
    ssdp_request = (
        "M-SEARCH * HTTP/1.1\r\n"
        "HOST: 239.255.255.250:1900\r\n"
        'MAN: "ssdp:discover"\r\n'
        "MX: 2\r\n"
        "ST: urn:schemas-upnp-org:device:MediaRenderer:1\r\n"
        "\r\n"
    ).encode("utf-8")

    locations: set[str] = set()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.settimeout(0.5)
    try:
        sock.sendto(ssdp_request, ("239.255.255.250", 1900))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                data, _ = sock.recvfrom(4096)
            except socket.timeout:
                continue
            text = data.decode("utf-8", errors="ignore")
            loc_match = re.search(r"(?im)^LOCATION:\s*(http://[^\r\n]+)", text)
            if loc_match:
                locations.add(loc_match.group(1).strip())
    except OSError:
        pass
    finally:
        sock.close()

    for loc in sorted(locations):
        parsed = _parse_dlna_device(loc)
        if parsed and parsed["ip"] not in seen_ips:
            seen_ips.add(parsed["ip"])
            devices.append(parsed)

    return devices


def _dlna_soap(control_url: str, action: str, inner_xml: str) -> None:
    control_url = validate_lan_http_url(control_url, "DLNA controlURL")
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        "<s:Body>"
        f'<u:{action} xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
        f"{inner_xml}"
        f"</u:{action}>"
        "</s:Body></s:Envelope>"
    ).encode("utf-8")
    req = urllib.request.Request(
        control_url,
        data=body,
        headers={
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": f'"urn:schemas-upnp-org:service:AVTransport:1#{action}"',
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=6) as resp:
        if resp.status >= 400:
            raise RuntimeError(f"DLNA device returned HTTP {resp.status}")


def _cast_firetv_adb(ip: str, stream_url: str, video_format: str) -> None:
    adb_bin = shutil.which("adb")
    if not adb_bin:
        raise RuntimeError(
            "ADB is not installed on this computer. Install `android-tools` / `adb`, "
            "or switch Fire TV mode to DLNA with a receiver app like Kodi or AirScreen."
        )
    ip = validate_lan_ip(ip, "Fire TV IP")
    target = f"{ip}:5555"

    conn = subprocess.run([adb_bin, "connect", target], capture_output=True, text=True, timeout=8)
    out = (conn.stdout + " " + conn.stderr).strip()
    if conn.returncode != 0 or "unable to connect" in out.lower() or "failed" in out.lower():
        raise RuntimeError(
            f"ADB could not connect to Fire TV at {target} ({out}). "
            "On Fire TV, enable Settings -> My Fire TV -> Developer Options -> ADB Debugging, "
            "and accept the authorization prompt on your TV."
        )

    mime = _mime_for_format(video_format)
    quoted_url = shlex.quote(stream_url)
    cmd = [
        adb_bin, "-s", target, "shell",
        "am", "start",
        "-a", "android.intent.action.VIEW",
        "-d", quoted_url,
        "-t", mime,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(
            f"Fire TV ADB launch failed: {err}. "
            "Make sure a video player like VLC or Kodi is installed on your Fire TV Stick."
        )


def _cast_firetv_dlna(ip: str, stream_url: str, title: str) -> None:
    ip = validate_lan_ip(ip, "DLNA / Fire TV IP")
    control_url = DLNA_CONTROL_URLS.get(ip)
    if not control_url:
        # Try a quick discovery pass to populate DLNA control URL
        discover_firetv_and_dlna(timeout=2.0)
        control_url = DLNA_CONTROL_URLS.get(ip)
    if not control_url:
        raise RuntimeError(
            f"No DLNA MediaRenderer found at {ip}. Open a DLNA receiver app (like Kodi or AirScreen) "
            "on your Fire TV Stick and click 'Scan Network', or switch Fire TV Mode to ADB over Wi-Fi."
        )

    safe_url = html.escape(stream_url)
    safe_title = html.escape(title[:120])
    didl = html.escape(
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
        f'<item id="0" parentID="-1" restricted="1"><dc:title>{safe_title}</dc:title>'
        f'<upnp:class>object.item.videoItem</upnp:class><res>{safe_url}</res></item></DIDL-Lite>'
    )
    _dlna_soap(
        control_url,
        "SetAVTransportURI",
        f"<InstanceID>0</InstanceID><CurrentURI>{safe_url}</CurrentURI><CurrentURIMetaData>{didl}</CurrentURIMetaData>",
    )
    _dlna_soap(control_url, "Play", "<InstanceID>0</InstanceID><Speed>1</Speed>")


def _remote_firetv(ip: str, key: str, mode: str = "adb") -> None:
    ip = validate_lan_ip(ip, "Fire TV IP")
    if mode == "dlna":
        control_url = DLNA_CONTROL_URLS.get(ip)
        if not control_url:
            raise RuntimeError(f"No DLNA control URL cached for {ip}. Click 'Scan Network' first.")
        if key == "Play":
            _dlna_soap(control_url, "Pause", "<InstanceID>0</InstanceID>")
        elif key in {"Home", "Back"}:
            _dlna_soap(control_url, "Stop", "<InstanceID>0</InstanceID>")
        return

    adb_bin = shutil.which("adb")
    if not adb_bin:
        raise RuntimeError("ADB is not installed.")
    keycode_map = {
        "Power": "26",      # KEYCODE_POWER
        "Up": "19",         # KEYCODE_DPAD_UP
        "Down": "20",       # KEYCODE_DPAD_DOWN
        "Left": "21",       # KEYCODE_DPAD_LEFT
        "Right": "22",      # KEYCODE_DPAD_RIGHT
        "Select": "23",     # KEYCODE_DPAD_CENTER
        "Info": "82",       # KEYCODE_MENU
        "Play": "85",       # KEYCODE_MEDIA_PLAY_PAUSE
        "Rev": "89",        # KEYCODE_MEDIA_REWIND
        "Fwd": "90",        # KEYCODE_MEDIA_FAST_FORWARD
        "Back": "4",        # KEYCODE_BACK
        "Home": "3",        # KEYCODE_HOME
        "VolumeDown": "25", # KEYCODE_VOLUME_DOWN
        "VolumeUp": "24",   # KEYCODE_VOLUME_UP
        "VolumeMute": "164",# KEYCODE_VOLUME_MUTE
    }
    kc = keycode_map.get(key)
    if not kc:
        return
    target = f"{ip}:5555"
    subprocess.run([adb_bin, "connect", target], capture_output=True, text=True, timeout=5)
    subprocess.run([adb_bin, "-s", target, "shell", "input", "keyevent", kc], capture_output=True, text=True, timeout=5)


# ---------------------------------------------------------------------------
# Unified Dispatchers
# ---------------------------------------------------------------------------

def discover_devices(device_type: str) -> list[dict[str, Any]]:
    dtype = (device_type or "roku").strip().lower()
    if dtype == "roku":
        return discover_rokus()
    if dtype == "chromecast":
        return discover_chromecasts()
    if dtype == "appletv":
        return discover_appletvs()
    if dtype == "firetv":
        return discover_firetv_and_dlna()
    raise ValueError(f"Unsupported device type: {device_type!r}")


def cast_media(
    device_type: str,
    target_ip: str,
    stream_url: str,
    title: str,
    video_format: str,
    firetv_mode: str = "adb",
    subtitle_url: str | None = None,
) -> None:
    dtype = (device_type or "roku").strip().lower()
    if dtype == "roku":
        _cast_roku(target_ip, stream_url, title, video_format)
    elif dtype == "chromecast":
        _cast_chromecast(target_ip, stream_url, title, video_format, subtitle_url=subtitle_url)
    elif dtype == "appletv":
        _cast_appletv(target_ip, stream_url)
    elif dtype == "firetv":
        if firetv_mode == "dlna":
            _cast_firetv_dlna(target_ip, stream_url, title)
        else:
            _cast_firetv_adb(target_ip, stream_url, video_format)
    else:
        raise ValueError(f"Unsupported device type: {device_type!r}")


def send_remote_command(
    device_type: str,
    target_ip: str,
    key: str,
    firetv_mode: str = "adb",
) -> None:
    if key not in ALLOWED_REMOTE_KEYS:
        raise ValueError(f"Unsupported remote key: {key!r}")
    dtype = (device_type or "roku").strip().lower()
    if dtype == "roku":
        _remote_roku(target_ip, key)
    elif dtype == "chromecast":
        _remote_chromecast(target_ip, key)
    elif dtype == "appletv":
        _remote_appletv(target_ip, key)
    elif dtype == "firetv":
        _remote_firetv(target_ip, key, mode=firetv_mode)
    else:
        raise ValueError(f"Unsupported device type: {device_type!r}")
