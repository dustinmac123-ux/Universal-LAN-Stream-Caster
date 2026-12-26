# Universal LAN Stream Caster

[![CI](https://github.com/dustinmac123-ux/Universal-LAN-Stream-Caster/actions/workflows/ci.yml/badge.svg)](https://github.com/dustinmac123-ux/Universal-LAN-Stream-Caster/actions/workflows/ci.yml)

**Version:** `2.5.0` | **Build:** `2026.12.26.1` | **License:** MIT

## Synopsis

**Universal LAN Stream Caster** is a self-hosted, zero-framework Python web application that turns your computer (Linux, Steam Deck, macOS, or Windows) into a unified casting hub and TV remote for your home Wi-Fi. Instead of juggling separate apps for each streaming box, you can cast web videos, live streams, browser tabs, local media libraries (with subtitles), and IPTV playlists directly to **Roku**, **Chromecast**, **Google TV**, **Apple TV (AirPlay)**, and **Fire TV Stick** devices — complete with authentic physical-style on-screen remotes, Chrome/Firefox/VLC companion extensions, a PIN-protected Phone Remote (with QR code & optional HTTPS), and native Android, iOS, and PWA mobile apps.

### Launch Trailer

[![Watch the Universal LAN Stream Caster Launch Trailer](assets/trailer-poster.jpg)](https://github.com/dustinmac123-ux/Universal-LAN-Stream-Caster/releases/download/v2.5.0/Universal-LAN-Stream-Caster-Trailer.mp4)

> **[▶ Watch / Download Launch Trailer (1080p MP4, 41s)](https://github.com/dustinmac123-ux/Universal-LAN-Stream-Caster/releases/download/v2.5.0/Universal-LAN-Stream-Caster-Trailer.mp4)** — hosted on the [v2.5.0 Release page](https://github.com/dustinmac123-ux/Universal-LAN-Stream-Caster/releases/tag/v2.5.0).

---

## Key Features & General Info

Universal LAN Stream Caster runs locally using Python's built-in standard-library HTTP server — **no web framework or cloud account required**.

Because smart TVs and streaming sticks communicate over local-network discovery protocols (SSDP, mDNS/Zeroconf, ECP, AirPlay, ADB, and UPnP/DLNA), the server runs directly on your own Wi-Fi/LAN and serves extracted, proxied, or live-remuxed streams straight to your TV with dynamic device-themed UI accents and floating status toasts.

### Supported Target Devices (Separated by Tabs in the UI)

| Device Tab | Discovery | Casting Method | Playback Controls |
| :--- | :--- | :--- | :--- |
| **Roku** | SSDP (`roku:ecp`) | Play On Roku (`15985`) / AirPlay fallback + native deep-links for YouTube (`837`), Vimeo (`13842`), and Tubi (`41468`) | Full physical Roku Remote (D-Pad/OK, Power, Back/Home, Replay/Search/`*`, Play/Rew/Fwd, Volume/Mute, 4 app shortcuts, keyboard typing) |
| **Chromecast / Google TV** | mDNS (`pychromecast`) | Google Default Media Receiver (port `8009`) | Pebble Remote (Play/Pause, Seek ±15s, Stop/Quit, Volume, Mute) |
| **Apple TV** | mDNS (`pyatv`) | AirPlay URL streaming | Siri Remote (Clickpad D-Pad/Select, Power/Sleep, Menu, Home, Play/Pause, Skip, Volume, Mute) |
| **Fire TV Stick** | ADB Wi-Fi + SSDP DLNA | **ADB mode** (opens streams in VLC/Kodi) or **DLNA mode** (Kodi, AirScreen, UPnP TVs) | Fire TV Remote (D-Pad/Select, Power, Back/Home/Menu, Play/Rew/Fwd, Volume/Mute in ADB; Pause/Stop in DLNA) |

### Supported Video Sources
- **Web URL / Live (`yt-dlp` & `streamlink`):**
  - **`yt-dlp`** extracts streams from 1,000+ VOD websites (Internet Archive, Vimeo, Reddit, Twitch VODs, etc.), with a **Quality / Resolution Picker** (`Load Qualities`).
  - **`streamlink`** handles live broadcasts (Twitch, Kick, YouTube Live, public TV/news streams) and acts as an automatic fallback in **Auto** mode.
  - **Direct Stream URLs:** Cast raw `.mp4` or `.m3u8` URLs directly with optional `Referer` forwarding and a local HTTP proxy.
  - **Optional Playwright Browser Sniffer:** Detects `.m3u8` / `.mp4` streams on JS-rendered HTML5 players when Playwright is installed.
- **Cast Tab / Screen (Live Browser Capture):**
  - Captures *any* non-DRM browser tab or screen (video + audio) directly from the web UI and encodes it on the fly via `ffmpeg` (with automatic **GPU hardware encoding**: VAAPI / NVENC / QSV on Linux, VideoToolbox on macOS, NVENC / AMF / QSV on Windows, and V4L2 M2M `h264_v4l2m2m` on Raspberry Pi) into a live HLS feed for your TV.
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
- **Phone Remote (QR Code + 4-Digit PIN + Optional HTTPS):**
  - Start with `--allow-lan-ui` (auto-generates a 4-digit PIN, or set your own with `--pin 1234`; add `--https` for encrypted TLS 1.2+ on port `8443`) and scan the **QR code** in the **Phone Remote** tab to control casting from your phone on the couch.
- **Companion Plugins, Extensions & Apps (Built Into the Web UI):**
  - **Chrome / Chromium / Edge / Brave (`extension/`) & Firefox (`extension-firefox/`):** Detects `.m3u8` and `.mp4` streams playing in your active browser tab (with `Referer` / `Origin` / `User-Agent` headers) and casts them to any supported TV in one click.
  - **VLC Media Player Extension (`vlc-extension/`):** Self-contained Lua extension (`universal_lan_caster.lua`) that casts whatever local video file or network stream is currently playing in VLC directly to Roku, Chromecast, Apple TV, or Fire TV (with device discovery, subtitle/HLS remux toggles, queue support, auto-pause, and playback remote controls) — installable in one click from the web UI.
  - **Mobile Apps (PWA, Native Android & Native iOS):** Install instantly to your phone's home screen as a PWA, or download the native Kotlin/Jetpack Compose (`android-app/`) and Swift/SwiftUI (`ios-app/`) projects straight from the **Companion Plugins, Extensions & Apps** card at the bottom of the web UI.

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
├── assets/               # Launch trailer poster image (1080p MP4 hosted on GitHub Releases)
├── android-app/          # Native Kotlin + Jetpack Compose Android companion app
├── ios-app/              # Native Swift + SwiftUI iPhone/iOS companion app
├── start.sh / start.bat  # One-click launchers for Linux/macOS and Windows
├── install-desktop.sh    # Linux / Steam Deck desktop shortcut & systemd --user auto-start installer
├── install-pi.sh         # Raspberry Pi / ARM headless appliance installer (apt + .venv + systemd)
├── Dockerfile            # Multi-arch container image (linux/amd64, linux/arm64, linux/arm/v7)
├── docker-compose.yml    # Ready-to-run host-network Docker Compose stack for Pi, NAS & homelabs
├── requirements.txt      # Python dependencies (yt-dlp, streamlink, pychromecast, pyatv, segno)
├── extension/            # Companion Chrome / Chromium / Edge / Brave Manifest V3 extension
├── extension-firefox/    # Companion Firefox Manifest V3 extension
├── vlc-extension/        # Companion VLC Media Player Lua extension + installer script
├── .github/workflows/    # GitHub Actions CI (Python 3.11 & 3.12 + Lua + OpenSSL tests)
├── tests/                # Automated security, core module, HTTPS & extension unit tests (59 tests)
├── CONTRIBUTING.md       # Contributor setup, testing & PR guidelines
├── LICENSE               # MIT License
└── README.md
```

---

## Requirements

- **Python 3.10+**
- **Python packages** (`requirements.txt`): `yt-dlp`, `streamlink`, `pychromecast`, `pyatv`, `segno`
- **`ffmpeg`** (recommended — required for live browser tab/screen casting, automatic MKV/WebM/AVI remuxing, and merging split video+audio streams)
- **`adb`** (optional — for Fire TV Stick ADB over Wi-Fi mode; DLNA mode works without `adb`)
- A **Roku, Chromecast, Google TV, Apple TV, or Fire TV Stick** on the same local Wi-Fi/LAN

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

### Raspberry Pi & ARM Linux (24/7 Headless Casting Hub)
Universal LAN Stream Caster runs natively on **Raspberry Pi OS (64-bit / 32-bit)** and other `arm64` / `armv7l` SBCs (with automatic `h264_v4l2m2m` hardware encoding on Pi 3/4 and fast multi-core `libx264` on Pi 5):
```bash
git clone https://github.com/dustinmac123-ux/Universal-LAN-Stream-Caster.git
cd Universal-LAN-Stream-Caster
./install-pi.sh                 # Installs ffmpeg/deps, .venv, and enables systemd service with --allow-lan-ui --https
./install-pi.sh --pin 1234      # Optional: set a fixed PIN instead of a random startup PIN
```

### Docker / Docker Compose (Multi-Arch: x86_64, ARM64, Raspberry Pi, NAS)
```bash
docker compose up -d --build
```
*(Uses `network_mode: host` so SSDP and mDNS TV auto-discovery work on your LAN, runs as a non-root user, and persists Queue/Favorites/Library/TLS certs in `./data`.)*

### Mobile Apps (Android & iPhone)

> **Important — Do NOT use `localhost` on your phone:** `localhost` always points to the device itself. To connect from Android or iPhone, both devices must be on the **same Wi-Fi network**, the server must be started with `--allow-lan-ui` (e.g. `./start.sh --allow-lan-ui` or `./start.sh --allow-lan-ui --https`), and you must open your computer's **LAN IP URL** (shown in the terminal on startup, in the **Phone Remote** tab, and in the **+ Android App** / **+ iPhone / iOS App** modals at the bottom of the web UI).

- **Instant Install (PWA — No App Store or Build Needed):**
  1. Start the server with `./start.sh --allow-lan-ui` (or add `--https` for encrypted TLS on port `8443`).
  2. Open the **Phone Remote** tab (or click **+ Android App** / **+ iPhone / iOS App** in the **Companion Plugins, Extensions & Apps** card at the bottom of the web UI) to scan the **QR code** or copy the LAN URL (e.g. `http://192.168.x.x:8088` or `https://192.168.x.x:8443`).
  3. *(If using `--https`)* Tap **Advanced → Proceed** (Chrome) or **Show Details → Visit this website** (Safari) once to accept the local self-signed certificate.
  4. Enter the **4-digit PIN** shown in the terminal and in the **Phone Remote** tab.
  5. Install to your home screen:
     - **Android (Chrome):** **Menu (⋮) → Install app** or **Add to Home screen**
     - **iPhone (Safari):** **Share → Add to Home Screen**
- **Native Android App (`android-app/`):** Full Kotlin + Jetpack Compose Android Studio project (`android-app/README.md`) with PIN auth, RFC 1918 LAN TLS support, device discovery, Quick Cast, and native remote controls. Click **+ Android App** in the web UI to download `universal-lan-caster-android-app.zip` or open `android-app/` directly in Android Studio.
- **Native iPhone / iOS App (`ios-app/`):** Full Swift + SwiftUI Xcode / SwiftPM project (`ios-app/README.md`) with `NSAllowsLocalNetworking`, PIN auth, RFC 1918 LAN TLS support, device discovery, Quick Cast, and native remote controls. Click **+ iPhone / iOS App** in the web UI to download `universal-lan-caster-ios-app.zip` or open `ios-app/` directly in Xcode.

### Optional: Install the Companion Browser Extension

#### Chrome / Chromium / Edge / Brave
1. Open `chrome://extensions` (or `edge://extensions` / `brave://extensions`).
2. Turn on **Developer mode** (top right).
3. Click **Load unpacked** and select the `extension/` folder inside this repository.
4. Make sure `caster.py` is running locally, play a video in any tab, click the extension toolbar icon (a badge displays how many streams were detected), pick your target device, and click **Cast**.

#### Firefox
- **Quick setup from the Web UI:** Click **+ Add Firefox Plugin** in the **Companion Plugins, Extensions & Apps** card at the bottom of the Universal LAN Stream Caster web UI (`http://localhost:8088`) to download the packaged `.xpi` add-on or copy `about:debugging#/runtime/this-firefox` and your local `extension-firefox/manifest.json` path.
- **Manual steps:**
  1. Open `about:debugging#/runtime/this-firefox` in Firefox.
  2. Click **Load Temporary Add-on…** and select `extension-firefox/manifest.json` (or the downloaded `.xpi`).
  3. Click the puzzle/extensions icon in Firefox's toolbar, pin **Universal LAN Stream Caster**, and grant site access when prompted.
  4. Make sure `caster.py` is running locally, play a video in any tab, click the toolbar icon, pick your target device, and click **Cast**.
     *(Note: Temporary add-ons in standard Firefox stay loaded until you close Firefox. For permanent unsigned installation, use Firefox Developer Edition / Nightly / LibreWolf with `xpinstall.signatures.required` set to `false` in `about:config` — clicking **Download .xpi Package** installs it directly — or sign it via Mozilla AMO as self-distributed.)*

### Optional: Install the VLC Media Player Extension
Cast the currently playing local video or network stream directly from VLC:

- **One-click in the Web UI (Recommended):** Click **+ Add VLC Plugin** in the **Companion Plugins, Extensions & Apps** card at the bottom of the Universal LAN Stream Caster web UI (`http://localhost:8088`) — it automatically installs `universal_lan_caster.lua` into your OS's VLC extensions directory (standard Linux, Steam Deck / Flatpak VLC at `~/.var/app/org.videolan.VLC/data/vlc/lua/extensions/`, macOS, or Windows).
- **CLI installer (Linux / Steam Deck / macOS):**
  ```bash
  ./vlc-extension/install-vlc-extension.sh
  ```
- **Manual Windows install:** Copy `vlc-extension/universal_lan_caster.lua` into `%APPDATA%\vlc\lua\extensions\`.
- **Usage:** Restart VLC, make sure `caster.py` is running, then open **View → Universal LAN Stream Caster**, click **Scan Network** (or enter your device IP), and click **Cast Current Video**.

### Optional: Enable Playwright Browser Sniffer
```bash
pip install playwright
playwright install chromium
```

---

## Usage Instructions

1. **Pick a Device Tab:** Choose **Roku**, **Chromecast**, **Apple TV**, or **Fire TV Stick** at the top of the page.
2. **Select Your Device:** Your first discovered device on the network is **auto-selected** on startup (or click **Scan Network** / enter the local IP manually — saved per device tab).
3. **Choose a Source Tab:**
   - **Web URL / Live:** Paste a webpage, live stream, or direct `.mp4`/`.m3u8` URL and click **Extract & Cast**. Optional power-user settings (Extractor, Quality, Remux, GPU encoding, Proxy, Referer) are tucked inside **`▸ Advanced Stream Options`**, and if a stream doesn't play on your TV, click **"Not playing on TV? Retry with Auto-Remux + Proxy"** in the Now Playing card.
   - **Cast Tab / Screen:** Click **Start Casting Tab / Screen**, select a browser tab or screen, check **"Also share tab audio"**, and wait ~5–8 seconds for live HLS buffering. (Enable **GPU hardware encoding** if supported on your system for lower CPU usage.)
   - **Local Files:** Click **Auto-Scan My Videos & Downloads** for instant one-click setup, or pick custom folders in **Scan Folders** and click **Scan Media**. Browse your indexed **Media Library** by category (**All**, **Movies**, **TV Shows**, **Recent**, **With Subtitles**), folder, search, or sort — or switch to **Folder Browser** to navigate directly.
   - **IPTV / M3U:** Load an `.m3u` URL or paste M3U text, search channels, and click **Cast**.
   - **Queue / History:** Manage your persistent **Up Next Queue** (**Play Next**, remove, clear), **Favorites**, and **Recent History**.
   - **Phone Remote:** View the LAN URL, 4-digit PIN, and scannable **QR code** — or click **Copy Phone Link & PIN** to send both to your phone in one click (when started with `--allow-lan-ui`).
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
- **Phone cannot reach the Phone Remote URL:**
  - Make sure you started the server with `--allow-lan-ui` and are opening your computer's **LAN IP** (e.g. `http://192.168.x.x:8088` or `https://192.168.x.x:8443`), **not** `localhost`.
  - Confirm both devices are on the same Wi-Fi network (Guest Wi-Fi / AP Client Isolation blocks device-to-device traffic).
  - Allow inbound TCP port `8088` (and `8443` if using `--https`) in your computer's local firewall (`ufw`, `firewalld`, or Windows Defender Firewall).
  - Forgot the 4-digit PIN? It is printed in the terminal when the server starts and displayed in the **Phone Remote** tab on your computer.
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
- **Path traversal, archive, & mobile TLS safety:** Local media and HLS file serving resolve and validate paths against their expected directories; on-the-fly Firefox `.xpi` and Android/iOS `.zip` packaging skips symlinks, hidden dotfiles, and build directories; native Android and iOS clients restrict self-signed TLS trust strictly to RFC 1918 private LAN and link-local IP ranges; dynamic UI lists render via `textContent` to prevent XSS.

### Verifying Security Locally
Run the automated security, core module, HTTPS, and extension test suite (59 tests — also run automatically on every push and pull request via GitHub Actions CI):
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

---

## Thank You

Thank you for trying **Universal LAN Stream Caster**! Whether you're casting a quick video from your browser, browsing your local movie collection on a Steam Deck, or controlling your living room TV from your phone, I hope this app makes streaming on your home network simpler and more enjoyable. If you find it useful, feel free to star the repository, share feedback, or open a pull request — happy casting!
