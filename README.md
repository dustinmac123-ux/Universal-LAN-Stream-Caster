# Universal LAN Stream Caster (Roku, Chromecast, Apple TV & Fire TV)

A lightweight, self-hosted Python web application and companion Chrome/Chromium extension for casting web videos, live streams, browser tabs, local media files, and IPTV playlists to **Roku**, **Chromecast / Google TV**, **Apple TV (AirPlay)**, and **Fire TV Stick (ADB / DLNA)** devices on your local network.

## Overview

The web UI separates target devices into four tabs (**Roku**, **Chromecast**, **Apple TV**, **Fire TV Stick**), each with its own network scanner, saved IP, and remote playback controls, while sharing all media sources:

- **Roku**: SSDP discovery (`roku:ecp`), Play On Roku (`15985`), and native channel deep-linking (YouTube `837`, Vimeo `13842`, Tubi `41468`).
- **Chromecast / Google TV**: mDNS discovery + Default Media Receiver via `pychromecast`.
- **Apple TV (AirPlay)**: mDNS discovery + AirPlay URL streaming via `pyatv`.
- **Fire TV Stick**: Supports both **ADB over Wi-Fi** (launches streams in VLC/Kodi) and **UPnP/DLNA MediaRenderer** (Kodi, AirScreen, Smart TVs).

### Features
- **Web URL & Live Stream Extraction**
  - **`yt-dlp`**: Supports 1,000+ websites (Internet Archive, Vimeo, Reddit, Twitch VODs, etc.).
  - **`streamlink`**: Purpose-built for live broadcasts (Twitch, Kick, YouTube Live, public TV/news streams).
  - **Native Roku App Deep-Linking**: Automatically launches YouTube, Vimeo, and Tubi URLs in their official Roku channels for full HD/4K playback with audio.
  - **Direct Stream URLs**: Cast raw `.mp4` or `.m3u8` URLs directly, with optional `Referer` forwarding and a local HTTP proxy.
  - **Optional Playwright Browser Sniffer**: Detects `.m3u8`/`.mp4` streams on JS-rendered HTML5 players when Playwright is installed.
- **Companion Chrome / Chromium Extension (`extension/`)**
  - Detects `.m3u8` and `.mp4` streams playing in your active browser tab (along with `Referer` / `User-Agent` headers) and casts them to your Roku in one click.
- **Live Browser Tab / Screen Casting**
  - Cast *any* non-DRM browser tab or screen (video + audio) directly from the web UI using live `ffmpeg` HLS encoding.
- **Local Video Files**
  - Browse folders on your computer and cast `.mp4`, `.m4v`, and `.mov` files directly with HTTP `Range` seeking, or automatically remux `.mkv`, `.webm`, `.avi`, `.flv`, and `.wmv` via `ffmpeg` to live HLS.
- **IPTV / `.m3u` Playlist Browser**
  - Load an `.m3u`/`.m3u8` playlist URL or paste M3U text, search by channel name or group, and cast in one click.
- **Built-in Remote Controls**
  - Play/Pause, Rewind, Fast Forward, Back, Home, and Volume controls via Roku ECP.

---

## Requirements

- **Python 3.10+**
- **`yt-dlp`**, **`streamlink`**, **`pychromecast`**, and **`pyatv`** (installed via `requirements.txt`)
- **`ffmpeg`** (recommended — required for live tab/screen casting, automatic MKV/WebM/AVI remuxing, and merging split video+audio streams)
- **`adb`** (optional — for Fire TV Stick ADB mode; DLNA mode works without `adb`)
- A **Roku, Chromecast, Apple TV, or Fire TV Stick** on the same local network

---

## Installation & Quick Start

```bash
git clone https://github.com/dustinmac123-ux/roku-caster.git
cd roku-caster
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 roku_caster.py
```

Open **http://localhost:8088** in your browser.

### Optional: Enable Playwright Browser Sniffer
```bash
pip install playwright
playwright install chromium
```

### Optional: Install the Companion Chrome / Chromium Extension
1. Open `chrome://extensions` (or `edge://extensions` / `brave://extensions`).
2. Enable **Developer mode** (top right).
3. Click **Load unpacked** and select the `extension/` folder inside this repository.
4. Make sure `roku_caster.py` is running locally, play a video in any tab, click the **Roku Stream Caster** toolbar icon (a badge shows how many streams were detected), and click **Cast**.

---

## Usage Instructions

1. **Select Your Roku:** Click **Scan Network** (or enter your Roku's local IP address manually — found on your Roku under *Settings → Network → About*).
2. **Choose a Source Tab:**
   - **Web URL / Live:** Paste a webpage, live stream, or direct `.mp4`/`.m3u8` URL and click **Extract & Cast to Roku**.
   - **Cast Tab / Screen:** Click **Start Casting Tab / Screen**, pick a browser tab or screen, check **"Also share tab audio"**, and wait ~5–8 seconds for live HLS buffering.
   - **Local Files:** Navigate to any folder containing video files and click **Cast**.
   - **IPTV / M3U:** Load an `.m3u` URL or paste M3U text, filter channels, and click **Cast**.

### CLI Options
```bash
python3 roku_caster.py [--host 0.0.0.0] [--port 8088] [--allow-lan-ui]
```
- `--host`: Interface to bind to (default `0.0.0.0` so your Roku can fetch local media/HLS/proxy streams).
- `--port`: Port for the local server (default `8088`).
- `--allow-lan-ui`: Optional flag to allow other devices on your LAN to open the web UI and control API (disabled by default for security).

---

## Device Setup & Troubleshooting

- **Roku (HTTP 403 error):** Go to **Settings → System → Advanced system settings → Control by mobile apps** and set it to **Enabled** or **Permissive**.
- **Chromecast / Google TV:** Uses standard Cast port `8009` on your local Wi-Fi.
- **Apple TV (AirPlay):** Go to **Settings → AirPlay and HomeKit → Allow Access** and set it to **Anyone on the Same Network** for passwordless AirPlay casting.
- **Fire TV Stick:**
  - *ADB mode:* Enable **Settings → My Fire TV → Developer Options → ADB Debugging**, accept the authorization prompt on your TV, and install **VLC** or **Kodi**.
  - *DLNA mode:* Open a DLNA receiver app (like **Kodi** with UPnP enabled or **AirScreen**) on your Fire TV Stick, then click **Scan Network**.
- **Device not found during Scan Network:** Ensure both devices are on the same Wi-Fi/subnet (not a guest network with client isolation), or enter the device IP manually.
- **Stream extracts fine but won't play:** Try enabling **Proxy stream through this computer** or **Remux through ffmpeg to local HLS**.
- **DRM-protected services** (Netflix, Disney+, Hulu, Prime Video, etc.) are not supported by `yt-dlp` or screen capture and should be played using their official TV apps.

---

## Security Notes

- **Localhost-only control by default:** The web UI (`/`) and all control/file-browsing APIs (`/api/*`) only accept connections from `localhost` (`127.0.0.1` / `::1`) unless `--allow-lan-ui` is explicitly passed. Only active media endpoints (`/hls/*`, `/local/*`, `/proxy/*`) are served to the LAN so your Roku can fetch streams.
- **Restricted CORS:** Cross-origin requests are only permitted from browser extension origins (`chrome-extension://`, `moz-extension://`) and `localhost`.
- **Private LAN Roku targets only:** ECP casting requests only allow private/local IP addresses.
- **Header sanitization & safe rendering:** Forwarded HTTP headers are allowlisted and sanitized against CRLF injection, and dynamic UI lists render via `textContent` to prevent XSS.
- **Do not expose this server to the public internet.** It is designed strictly for trusted home/local networks.

---

## Disclaimer & Liability Notice

This software is provided **"as is"**, without warranty of any kind, express or implied, for personal and lawful use on your own local network.

**The author and contributors are not responsible or liable for what you choose to play, stream, cast, or access using this software, nor for where any video or media stream is hosted.** This tool does not host, provide, index, or endorse any media content or third-party websites. You are solely responsible for ensuring that your use of this software complies with all applicable local, national, and international laws, copyright regulations, and the terms of service of any websites or platforms you access.
