# Roku Stream Caster

A lightweight Python web app + companion Chrome/Chromium extension that extracts and casts video streams from almost any source to a Roku device on your local network via Roku's External Control Protocol (ECP).

## Features
- **Zero web-framework dependencies** — uses Python's standard library (`http.server`, `socket`, `urllib`).
- **Automatic Roku discovery** via SSDP (`roku:ecp`), with manual IP entry fallback.
- **Multi-source extraction**:
  - **`yt-dlp`** — 1,000+ VOD websites (Vimeo, Internet Archive, Reddit, Twitch VODs, etc.).
  - **`streamlink`** — live streams (Twitch, Kick, YouTube Live, public TV/news broadcasts).
  - **Native Roku app deep-linking** — YouTube (`837`), Vimeo (`13842`), and Tubi (`41468`) launch directly in their official Roku apps.
  - **Direct Stream URLs** — cast raw `.mp4` / `.m3u8` links with custom headers and local HTTP proxy.
  - **Optional Playwright browser sniffer** — detects `.m3u8`/`.mp4` streams on JS-rendered HTML5 players if `playwright` is installed.
- **Companion Chrome/Chromium Extension (`extension/`)** — detects `.m3u8` / `.mp4` streams playing in your real browser tabs (with their `Referer`/`User-Agent` headers) and casts them to your Roku in one click.
- **Live Browser Tab / Screen Casting** — cast *any* non-DRM browser tab or screen (video + audio) directly from the web UI via live `ffmpeg` HLS encoding.
- **Local video file casting** — browse folders on your computer and cast `.mp4`/`.m4v`/`.mov` directly with HTTP `Range` seeking, or automatically remux `.mkv`/`.webm`/`.avi` via **`ffmpeg`** to live HLS.
- **IPTV / `.m3u` playlist browser** — load an `.m3u`/`.m3u8` playlist URL (or paste M3U text), search channels, and cast in one click.
- **Built-in playback controls** — Play/Pause, Rewind, Forward, Back, Home, and Volume controls.

## Quick Start

```bash
git clone https://github.com/dustinmac123-ux/roku-caster.git
cd roku-caster
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 roku_caster.py
```

Then open **http://localhost:8088** in your browser.

## Installing the Companion Chrome / Chromium Extension

1. Open `chrome://extensions` (or `edge://extensions` / `brave://extensions`).
2. Turn on **Developer mode** (top right).
3. Click **Load unpacked** and select the `extension/` folder inside this repo.
4. Browse to any site with a video, press Play, click the **Roku Stream Caster** toolbar icon (it shows a badge count when streams are detected), and click **Cast**.

## Optional Extras
- **`ffmpeg`** (recommended): Enables live browser tab/screen casting, automatic MKV/WebM/AVI remuxing, and split video+audio merging.
- **Playwright browser sniffer** (optional):
  ```bash
  pip install playwright
  playwright install chromium
  ```

## Roku Settings Note

If casting returns **HTTP 403**, enable external control on your Roku:
**Settings → System → Advanced system settings → Control by mobile apps → Enabled (or Permissive)**.
