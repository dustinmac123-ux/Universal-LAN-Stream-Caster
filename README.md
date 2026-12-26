# Universal LAN Stream Caster

[![CI](https://github.com/dustinmac123-ux/Universal-LAN-Stream-Caster/actions/workflows/ci.yml/badge.svg)](https://github.com/dustinmac123-ux/Universal-LAN-Stream-Caster/actions/workflows/ci.yml)

**Release:** `Public Beta` | **Version:** `2.5.0-beta.1` | **Build:** `2026.12.25.10` | **License:** MIT

> **Public Beta Notice:** Welcome to the first public beta of Universal LAN Stream Caster! Core casting, all four physical device remotes, browser/VLC extensions, and API security hardening are feature-complete and verified by 56 automated tests. Please open an issue on GitHub for bug reports or device quirks (and report any security issues privately).

A lightweight, self-hosted Python web application with companion Chrome/Chromium, Firefox, and VLC Media Player extensions for casting web videos, live streams, browser tabs, local media files (with subtitles), and IPTV playlists to **Roku**, **Chromecast / Google TV**, **Apple TV (AirPlay)**, and **Fire TV Stick (ADB / DLNA)** devices on your local network.

---

## General Info

Universal LAN Stream Caster runs locally on your computer (Linux, Steam Deck, macOS, or Windows) using Python's built-in standard-library HTTP server — **no web framework required**.

Because smart TVs and streaming sticks communicate over local-network discovery protocols (SSDP, mDNS/Zeroconf, ECP, AirPlay, ADB, and UPnP/DLNA), the server runs on your own Wi-Fi/LAN and serves extracted, proxied, or live-remuxed streams directly to your TV.

### Supported Target Devices (Separated by Tabs in the UI)

| Device Tab | Discovery | Casting Method | Playback Controls |
| :--- | :--- | :--- | :--- |
| **Roku** | SSDP (`roku:ecp`) | Play On Roku (`15985`) + native deep-links for YouTube (`837`), Vimeo (`13842`), and Tubi (`41468`) | Play/Pause, Rewind, Forward, Back, Home, Volume, Mute |
| **Chromecast / Google TV** | mDNS (`pychromecast`) | Google Default Media Receiver (port `8009`) | Play/Pause, Seek ±15s, Stop/Quit, Volume, Mute |
| **Apple TV** | mDNS (`pyatv`) | AirPlay URL streaming | Play/Pause, Skip Back/Forward, Menu, Home, Volume |
| **Fire TV Stick** | ADB Wi-Fi + SSDP DLNA | **ADB mode** (opens streams in VLC/Kodi) or **DLNA mode** (Kodi, AirScreen, UPnP TVs) | Play/Pause, Rewind, Forward, Back, Home, Volume, Mute (ADB); Pause/Stop (DLNA) |

### Supported Video Sources
- **Web URL / Live (`yt-dlp` & `streamlink`):**
  - **`yt-dlp`** extracts streams from 1,000+ VOD websites (Internet Archive, Vimeo, Reddit, Twitch VODs, etc.), with a **Quality / Resolution Picker** (`Load Qualities`).
  - **`streamlink`** handles live broadcasts (Twitch, Kick, YouTube Live, public TV/news streams) and acts as an automatic fallback in **Auto** mode.
  - **Direct Stream URLs:** Cast raw `.mp4` or `.m3u8` URLs directly with optional `Referer` forwarding and a local HTTP proxy.
  - **Optional Playwright Browser Sniffer:** Detects `.m3u8` / `.mp4` streams on JS-rendered HTML5 players when Playwright is installed.
- **Cast Tab / Screen (Live Browser Capture):**
  - Captures *any* non-DRM browser tab or screen (video + audio) directly from the web UI and encodes it on the fly via `ffmpeg` (with optional **GPU hardware encoding**: VAAPI / NVENC / QSV) into a live HLS feed for your TV.
- **Local Media Library, Scanner & Menu System:**
  - Choose which folders to scan (**Scan Folders** sub-tab) with one-click quick-add chips for `Videos`, `Downloads`, `Movies`, `Desktop`, and auto-detected external drives / Steam Deck SD cards, or add any custom folder path.
  - Recursive **Scan Media** indexer builds a searchable local library with **All / Movies / TV Shows / Recent / With Subtitles** category menu filters, folder filter, and sorting (`Name A–Z`, `Newest`, `Largest`).
  - Also includes a direct **Folder Browser** with one-click **+ Add to Library**, direct HTTP `Range` streaming for `.mp4`/`.m4v`/`.mov`, automatic `ffmpeg` HLS remuxing for `.mkv`/`.webm`/`.avi`, and automatic `.srt`/`.vtt` subtitle detection (`CC` badge).
- **IPTV / `.m3u` Playlists:**
  - Load an `.m3u` / `.m3u8` playlist URL or paste raw M3U text, search by channel name or group, and cast in one click.
- **Queue, Favorites & History:**
  - Persistent **Up Next Queue** (with **Play Next**), **Favorites**, and **Recent History** saved locally in `~/.config/universal-lan-caster/state.json`.
- **Physical-Style Remotes for Every Device:**
  - Automatically switches to an authentic physical remote matching your selected device tab:
    - **Roku Remote:** Matte-black chassis, blinking purple LED, Power, Back/Home, purple cross D-Pad + OK, Instant Replay/Search/`*` Options, Rewind/Play/Forward, side Volume/Mute rocker, 4 channel shortcuts (Netflix, YouTube, Disney+, Tubi), Roku keyboard text sender, and optional PC keyboard arrow navigation.
    - **Chromecast / Google TV Remote:** Snow-white pebble layout with circular Seek (±15s) / Volume / Play-Pause ring, Stop/Quit Cast, and Mute.
    - **Apple TV Siri Remote:** Brushed-silver aluminum chassis with circular clickpad D-Pad + Select, Power/Sleep, Back/Menu, TV/Home, Play/Pause, Skip, Mute, and vertical Volume rocker.
    - **Fire TV Stick Remote:** Matte-black Alexa Voice Remote layout with circular D-Pad + Select, Power, Back/Home/Menu, playback controls, and Volume/Mute.
- **Phone Remote (QR Code + 4-Digit PIN):**
  - Start with `--allow-lan-ui` (auto-generates a 4-digit PIN, or set your own with `--pin 1234`) and scan the **QR code** in the **Phone Remote** tab to control casting from your phone on the couch.
- **Companion Browser Extensions (`extension/` for Chrome/Chromium & `extension-firefox/` for Firefox):**
  - Detects `.m3u8` and `.mp4` streams playing in your active browser tab (along with `Referer` / `Origin` / `User-Agent` headers) and casts them to your chosen device (Roku, Chromecast, Apple TV, or Fire TV) in one click.
- **VLC Media Player Extension (`vlc-extension/`):**
  - Self-contained Lua extension (`universal_lan_caster.lua`) that casts whatever local video file or network stream is currently playing in VLC directly to Roku, Chromecast, Apple TV, or Fire TV (with device discovery, subtitle/HLS remux toggles, queue support, auto-pause, and playback remote controls).

---

## Project Structure

```text
Universal-LAN-Stream-Caster/
├── caster.py             # Main local web server, API, extractors, proxy & subtitles
├── hls_manager.py        # FFmpeg HLS remuxing, live capture encoding & header/URL sanitization
├── device_backends.py    # Multi-device discovery, casting, and remote control backends
├── state_store.py        # Persistent JSON store for Queue, Favorites, History & Media Library
├── roku_caster.py        # Backwards-compatible CLI/module shim for caster.py
├── static/               # Web UI frontend & PWA (index.html, style.css, app.js, icon.svg, manifest.json)
├── android-app/          # Native Kotlin + Jetpack Compose Android companion app
├── ios-app/              # Native Swift + SwiftUI iPhone/iOS companion app
├── start.sh / start.bat  # One-click launchers for Linux/macOS and Windows
├── install-desktop.sh    # Linux / Steam Deck desktop shortcut & systemd --user auto-start installer
├── requirements.txt      # Python dependencies (yt-dlp, streamlink, pychromecast, pyatv, segno)
├── extension/            # Companion Chrome / Chromium / Edge / Brave Manifest V3 extension
├── extension-firefox/    # Companion Firefox Manifest V3 extension
├── vlc-extension/        # Companion VLC Media Player Lua extension + installer script
├── .github/workflows/    # GitHub Actions CI (Python 3.11 & 3.12 + Lua + OpenSSL tests)
├── tests/                # Automated security, core module, HTTPS & extension unit tests (56 tests)
├── LICENSE               # MIT License
└── README.md
```

---

## Requirements

- **Python 3.10+**
- **Python packages** (`requirements.txt`): `yt-dlp`, `streamlink`, `pychromecast`, `pyatv`, `segno`
- **`ffmpeg`** (recommended — required for live browser tab/screen casting, automatic MKV/WebM/AVI remuxing, and merging split video+audio streams)
- **`adb`** (optional — for Fire TV Stick ADB over Wi-Fi mode; DLNA mode works without `adb`)
- A **Roku, Chromecast / Google TV, Apple TV, or Fire TV Stick** on the same local Wi-Fi/LAN

---

## Installation & Quick Start

### One-Click Launch (Recommended)
```bash
git clone https://github.com/dustinmac123-ux/Universal-LAN-Stream-Caster.git
cd Universal-LAN-Stream-Caster
./start.sh              # Linux / Steam Deck / macOS (or double-click start.bat on Windows)
```
`start.sh` / `start.bat` automatically creates `.venv`, installs dependencies, starts the server, and opens **http://localhost:8088** in your browser.

To also enable **Phone Remote (QR code + PIN)** on your home Wi-Fi (add `--https` for encrypted TLS 1.2+ on shared Wi-Fi):
```bash
./start.sh --allow-lan-ui
./start.sh --allow-lan-ui --https
```

To add a **Linux / Steam Deck app menu shortcut** (and optionally auto-start in the background on login):
```bash
./install-desktop.sh            # App menu shortcut only
./install-desktop.sh --service  # App menu shortcut + systemd --user background service
```

### Mobile Apps (Android & iPhone)
- **Instant Install (PWA — No App Store or Build Needed):** Start the server with `./start.sh --allow-lan-ui` (or `--allow-lan-ui --https`), open the Phone Remote URL on your phone, and tap:
  - **iPhone (Safari):** **Share → Add to Home Screen**
  - **Android (Chrome):** **Menu (⋮) → Add to Home screen / Install app**
- **Native Android App (`android-app/`):** Full Kotlin + Jetpack Compose Android Studio project (`android-app/README.md`) with PIN auth, LAN TLS support, device discovery, Quick Cast, and native remote controls.
- **Native iPhone / iOS App (`ios-app/`):** Full Swift + SwiftUI Xcode / SwiftPM project (`ios-app/README.md`) with `NSAllowsLocalNetworking`, PIN auth, LAN TLS support, device discovery, Quick Cast, and native remote controls.

### Optional: Install the Companion Browser Extension

#### Chrome / Chromium / Edge / Brave
1. Open `chrome://extensions` (or `edge://extensions` / `brave://extensions`).
2. Turn on **Developer mode** (top right).
3. Click **Load unpacked** and select the `extension/` folder inside this repository.
4. Make sure `roku_caster.py` is running locally, play a video in any tab, click the extension toolbar icon (a badge displays how many streams were detected), pick your target device, and click **Cast**.

#### Firefox
- **Quick setup from the Web UI:** Click **+ Add Firefox Plugin** in the **Companion Plugins & Extensions** card at the bottom of the Universal LAN Stream Caster web UI (`http://localhost:8088`) to download the packaged `.xpi` add-on or copy `about:debugging#/runtime/this-firefox` and your local `extension-firefox/manifest.json` path.
- **Manual steps:**
  1. Open `about:debugging#/runtime/this-firefox` in Firefox.
  2. Click **Load Temporary Add-on…** and select `extension-firefox/manifest.json` (or the downloaded `.xpi`).
  3. Click the puzzle/extensions icon in Firefox's toolbar, pin **Universal LAN Stream Caster**, and grant site access when prompted.
  4. Make sure `roku_caster.py` is running locally, play a video in any tab, click the toolbar icon, pick your target device, and click **Cast**.
     *(Note: Temporary add-ons in standard Firefox stay loaded until you close Firefox. For permanent unsigned installation, use Firefox Developer Edition / Nightly / LibreWolf with `xpinstall.signatures.required` set to `false` in `about:config` — clicking **Download .xpi Package** installs it directly — or sign it via Mozilla AMO as self-distributed.)*

### Optional: Install the VLC Media Player Extension
Cast the currently playing local video or network stream directly from VLC:

- **One-click in the Web UI (Recommended):** Click **+ Add VLC Plugin** in the **Companion Plugins & Extensions** card at the bottom of the Universal LAN Stream Caster web UI (`http://localhost:8088`) — it automatically installs `universal_lan_caster.lua` into your OS's VLC extensions directory (Linux, Steam Deck Flatpak VLC, macOS, or Windows).
- **CLI installer (Linux / Steam Deck / macOS):**
  ```bash
  ./vlc-extension/install-vlc-extension.sh
  ```
- **Manual Windows install:** Copy `vlc-extension/universal_lan_caster.lua` into `%APPDATA%\vlc\lua\extensions\`.
- **Usage:** Restart VLC, make sure `roku_caster.py` is running, then open **View → Universal LAN Stream Caster**, click **Scan Network** (or enter your device IP), and click **Cast Current Video**.

### Optional: Enable Playwright Browser Sniffer
```bash
pip install playwright
playwright install chromium
```

---

## Usage Instructions

1. **Pick a Device Tab:** Choose **Roku**, **Chromecast**, **Apple TV**, or **Fire TV Stick** at the top of the page.
2. **Select Your Device:** Click **Scan Network** to auto-discover devices on your LAN, or enter the device's local IP address manually (saved per device tab).
3. **Choose a Source Tab:**
   - **Web URL / Live:** Paste a webpage, live stream, or direct `.mp4`/`.m3u8` URL. Optionally click **Load Qualities** to choose a specific resolution, **+ Queue** to queue it for later, or **★ Favorite** to bookmark it, then click **Extract & Cast**.
   - **Cast Tab / Screen:** Click **Start Casting Tab / Screen**, select a browser tab or screen, check **"Also share tab audio"**, and wait ~5–8 seconds for live HLS buffering. (Enable **GPU hardware encoding** if supported on your system for lower CPU usage.)
   - **Local Files:** Pick folders in **Scan Folders** (or use quick-add for Videos/Downloads/SD cards), click **Scan Media**, and browse your indexed **Media Library** by category (**All**, **Movies**, **TV Shows**, **Recent**, **With Subtitles**), folder, search, or sort — or switch to **Folder Browser** to navigate directly.
   - **IPTV / M3U:** Load an `.m3u` URL or paste M3U text, search channels, and click **Cast**.
   - **Queue / History:** Manage your persistent **Up Next Queue** (**Play Next**, remove, clear), **Favorites**, and **Recent History**.
   - **Phone Remote:** View the LAN URL, 4-digit PIN, and scannable **QR code** to control casting from your phone on the same Wi-Fi (when started with `--allow-lan-ui`).
4. **Control Playback with Device Remotes & Monitor Encoding:** Use the dedicated physical-style remote below the source card (automatically matching **Roku**, **Chromecast**, **Apple TV**, or **Fire TV Stick**, with Roku text typing, channel shortcuts, and optional PC keyboard navigation). Whenever `ffmpeg` is actively remuxing or live-capturing, a live status bar displays the mode, encoder, elapsed time, and a **Stop Stream** button, and a floating toast shows instant status feedback.

### CLI Options
```bash
python3 caster.py [--host 0.0.0.0] [--port 8088] [--allow-lan-ui] [--pin 1234] [--https] [--https-port 8443]
```
*(You can also run `python3 roku_caster.py` as a backwards-compatible alias.)*
- `--host`: Interface to bind to (default `0.0.0.0` so your TV/streaming device can fetch local media, HLS, subtitles, and proxy streams).
- `--port`: Port for the local HTTP server and TV media streams (default `8088`).
- `--allow-lan-ui`: Enables the **Phone Remote** on your LAN (auto-generates a 4-digit PIN unless `--pin` is provided).
- `--pin`: Custom PIN to protect Phone Remote LAN access.
- `--https`: Also starts an encrypted **TLS 1.2+ HTTPS** listener (auto-generating a self-signed certificate with `localhost` + LAN IP SANs via `openssl`) for Phone Remote on shared Wi-Fi, while keeping `--port` over HTTP so smart TVs can fetch media streams without certificate errors.
- `--https-port`: Port for the optional HTTPS listener (default `8443`).
- `--tls-cert` / `--tls-key`: Optional paths to custom PEM certificate and private key files when using `--https`.

---

## Device Setup & Troubleshooting

- **Roku (Roku OS 14–16+):** YouTube, Vimeo, and Tubi launch natively via ECP. Because Roku OS 14–16 removed the legacy Play On Roku (`15985`) endpoint, casting **Cast Tab / Screen**, **Local Files**, **IPTV**, or arbitrary `yt-dlp` streams automatically falls back to **AirPlay** — enable **Settings → Apple AirPlay and HomeKit → AirPlay: On** (and set **Require Code** to **Off**) on your Roku TV. For remote controls, also ensure **Settings → System → Advanced system settings → Control by mobile apps** is **Enabled** or **Permissive**.
- **Chromecast / Google TV:** Uses standard Cast port `8009` on your local Wi-Fi.
- **Apple TV (AirPlay):** Go to **Settings → AirPlay and HomeKit → Allow Access** and set it to **Anyone on the Same Network** for passwordless AirPlay casting.
- **Fire TV Stick:**
  - *ADB mode:* Enable **Settings → My Fire TV → Developer Options → ADB Debugging**, accept the authorization prompt on your TV, and install **VLC** or **Kodi**.
  - *DLNA mode:* Open a DLNA receiver app (such as **Kodi** with UPnP enabled or **AirScreen**) on your Fire TV Stick, then click **Scan Network**.
- **Device not found during Scan Network:** Ensure both devices are on the same Wi-Fi/subnet (not a guest network with client isolation), or enter the IP manually.
- **Stream extracts fine but won't play:** Try enabling **Proxy stream through this computer** or **Remux through ffmpeg to local HLS**.
- **DRM-protected services** (Netflix, Disney+, Hulu, Prime Video, etc.) are not supported by `yt-dlp` or screen capture and should be played using their official TV apps.

---

## Security

Universal LAN Stream Caster is designed for **trusted home/local networks** and includes layered defenses against unauthorized LAN access, cross-site browser attacks, and DNS rebinding:

### Network & Access Control
- **Localhost-only control by default:** The web UI (`/`) and all control/file-browsing APIs (`/api/*`) only accept connections from `localhost` (`127.0.0.1` / `::1`) unless `--allow-lan-ui` is explicitly passed. Only active media streaming routes (`/hls/*`, `/local/*`, `/sub/*`, `/proxy/*`) are served to the LAN so your TV or streaming stick can fetch playback streams.
- **Phone Remote PIN, concurrency, & token lifecycle:** When `--allow-lan-ui` is enabled, LAN clients authenticate with a 4-digit PIN (auto-generated unless `--pin` is set) using an `HttpOnly; SameSite=Lax` session cookie (`caster_auth`) with a 24-hour TTL and FIFO eviction, guarded by thread-safe locking (`AUTH_LOCK`), per-IP rate limiting (5 failed attempts triggers a 60-second lockout), and bounded failure tracking (256 IP cap).
- **Optional self-signed HTTPS for Phone Remote (`--https`):** Pass `--allow-lan-ui --https` to serve the UI and Phone Remote over TLS 1.2+ on port `8443` (with `Secure` PIN cookies, `0600` private key permissions, and an automatic `https://` QR code) while keeping port `8088` on HTTP strictly for TV media stream delivery.
- **Host-only local installation:** `POST /api/vlc-plugin/install` is restricted to `localhost` even when `--allow-lan-ui` is enabled, so Phone Remote LAN clients cannot write files to the host computer.

### Cross-Site (CSRF), CORS, & DNS Rebinding Protection
- **Host header validation (anti–DNS rebinding):** All control endpoints (`/`, `/api/*`, `OPTIONS`) reject any `Host` header that is not `localhost` or a plain IPv4/IPv6 literal with `403 Forbidden`.
- **Origin header enforcement:** Requests carrying an `Origin` header are rejected with `403 Forbidden` unless the origin is `localhost` / loopback, matches the request's own validated LAN IP `Host` (for Phone Remote), or is a companion browser extension (`chrome-extension://` / `moz-extension://`). `Origin: null` is always rejected.
- **Strict JSON `Content-Type`:** All JSON `POST` routes (including `/api/auth/pin`) require `Content-Type: application/json` and return `415 Unsupported Media Type` otherwise, preventing CORS-preflightless cross-site `text/plain` or form `POST` attacks. (`/api/capture/chunk` is the sole binary upload exception and still enforces `Host`, `Origin`, and access control.)
- **Browser hardening headers:** Responses include `X-Content-Type-Options: nosniff` on API/UI responses and `X-Frame-Options: DENY` on `/` to prevent clickjacking.

### Input, File, & Plugin Safety
- **Target, SSDP/DLNA, & CLI validation:** Casting, remote control, and SSDP/DLNA discovery URLs are restricted to private/local IP addresses with a 512 KB cap on discovery XML responses; subprocess calls (`ffprobe`, `yt-dlp`, `streamlink`) pass `--` option terminators before URLs/filenames; URLs, `format_id`, JSON payloads, HTTP `Range` offsets (including suffix ranges & empty files), and forwarded media headers are validated and sanitized against CRLF/protocol/shell injection (`shlex.quote` for ADB, XML escaping for DLNA).
- **Path traversal & archive safety:** Local media and HLS file serving resolve and validate paths against their expected directories; on-the-fly Firefox `.xpi` packaging skips symlinks and hidden dotfiles; dynamic UI lists render via `textContent` to prevent XSS.

### Verifying Security Locally
Run the automated security, core module, HTTPS, and extension test suite (56 tests — also run automatically on every push and pull request via GitHub Actions CI):
```bash
python3 -m unittest discover -s tests -v
```

> **Important:** Do **not** expose this server to the public internet or forward its port on your router. If you discover a security issue, please report it privately rather than posting exploit details in a public issue.

---

## Contributing

Pull requests, bug reports, device fixes, and feature ideas are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) for local setup, test commands, and PR guidelines.

## License

Licensed under the [MIT License](LICENSE).

## Disclaimer & Liability Notice

This software is provided **"as is"**, without warranty of any kind, express or implied, for personal and lawful use on your own local network.

**The author and contributors are not responsible or liable for what you choose to play, stream, cast, or access using this software, nor for where any video or media stream is hosted.** This tool does not host, provide, index, or endorse any media content or third-party websites. You are solely responsible for ensuring that your use of this software complies with all applicable local, national, and international laws, copyright regulations, and the terms of service of any websites or platforms you access.
