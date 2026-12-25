# Roku Stream Caster

A lightweight Python web app that extracts and casts video streams from multiple sources to a Roku device on your local network via Roku's External Control Protocol (ECP).

## Features
- **Zero web-framework dependencies** — uses Python's standard library (`http.server`, `socket`, `urllib`).
- **Automatic Roku discovery** via SSDP (`roku:ecp`), with manual IP entry fallback.
- **Multi-source extraction**:
  - **`yt-dlp`** — 1,000+ VOD websites (Vimeo, Internet Archive, Reddit, Twitch VODs, etc.).
  - **`streamlink`** — live streams (Twitch, Kick, YouTube Live, public TV/news broadcasts).
  - **Native Roku app deep-linking** — YouTube (`837`), Vimeo (`13842`), and Tubi (`41468`) launch directly in their official Roku apps.
  - **Direct Stream URLs** — cast raw `.mp4` / `.m3u8` links with an optional `Referer` header and local HTTP proxy.
  - **Optional Playwright browser sniffer** — detects `.m3u8`/`.mp4` streams on JS-rendered HTML5 players if `playwright` is installed.
- **Local video file casting** — browse folders on your computer and cast `.mp4`/`.m4v`/`.mov` directly with HTTP `Range` seeking, or automatically remux `.mkv`/`.webm`/`.avi` via **`ffmpeg`** to live HLS.
- **Automatic `ffmpeg` HLS remuxing** — also merges split `yt-dlp` video+audio streams on the fly so Roku plays them with audio.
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

### Optional Extras
- **`ffmpeg`** (recommended): Enables automatic MKV/WebM/AVI remuxing and split video+audio merging.
- **Playwright browser sniffer** (optional):
  ```bash
  pip install playwright
  playwright install chromium
  ```

### CLI Flags
- `--port 9000` — change the web UI port (default `8088`).
- `--host 0.0.0.0` — bind address (default `0.0.0.0` so your Roku can reach local streams/HLS/proxy).

## Roku Settings Note

If casting returns **HTTP 403**, enable external control on your Roku:
**Settings → System → Advanced system settings → Control by mobile apps → Enabled (or Permissive)**.
