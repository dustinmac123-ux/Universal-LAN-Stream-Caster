# Roku Stream Caster

A lightweight Python script with a local web UI that extracts direct video streams using `yt-dlp` and casts them to a Roku device on your local network via Roku's External Control Protocol (ECP).

## Features
- **Zero web-framework dependencies** — uses Python's standard library (`http.server`, `socket`, `urllib`) plus `yt-dlp`.
- **Automatic Roku discovery** via SSDP (`roku:ecp`), with manual IP entry fallback.
- **Native YouTube casting** — YouTube links launch directly in Roku's YouTube channel (`837`) in full resolution with audio.
- **Roku-friendly stream selection** — prefers single-file MP4 (H.264/AAC) or HLS (`.m3u8`) streams for Roku's built-in **Play On Roku** receiver (`15985`).
- **Direct Stream URL mode** — optionally skip `yt-dlp` to cast raw `.mp4` / `.m3u8` URLs directly (with optional custom `Referer` header).
- **Optional local HTTP proxy** — forwards `Range` requests and extracted `Referer`/`User-Agent` headers for sites that reject direct requests from the Roku.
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

> **Why it runs locally:** Roku discovery (SSDP) and casting (ECP on port `8060`) only work on your private local network, so the server must run on a device connected to the same Wi-Fi/LAN as your Roku.

### Optional CLI Flags
- `--port 9000` — change the web UI port (default `8088`).
- `--host 0.0.0.0` — bind address (default `0.0.0.0` so your Roku can reach the optional stream proxy).

## Roku Settings Note

If casting returns **HTTP 403**, enable external control on your Roku:
**Settings → System → Advanced system settings → Control by mobile apps → Enabled (or Permissive)**.
