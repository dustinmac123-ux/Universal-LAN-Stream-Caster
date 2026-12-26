# Universal LAN Stream Caster — Android App

Native **Kotlin + Jetpack Compose** companion app for Android (minSdk 26 / Android 8.0+).

## Features
- Connects to your local Universal LAN Stream Caster server over HTTP (`:8088`) or self-signed LAN HTTPS (`--https`, `:8443`) with 4-digit PIN cookie authentication.
- Supports **Roku**, **Chromecast**, **Apple TV**, and **Fire TV** with LAN auto-discovery.
- Quick-cast any web/live stream URL and stop active streams.
- Native physical-style remote with purple Roku cross D-Pad, Power, Back, Home, playback controls, Volume/Mute, Roku channel shortcuts (Netflix, YouTube, Disney+, Tubi), and Roku on-screen keyboard text input.

## Build & Install
1. Open `android-app/` in **Android Studio** (Jellyfish or newer).
2. Connect your Android phone via USB (with USB Debugging enabled) or start an emulator, and click **Run** — or build an APK from the terminal:
   ```bash
   cd android-app
   ./gradlew assembleDebug
   ```
3. Start the server on your computer with Phone Remote enabled:
   ```bash
   ./start.sh --allow-lan-ui
   # or with encrypted HTTPS:
   ./start.sh --allow-lan-ui --https
   ```
4. Enter the server URL and 4-digit PIN in the app and tap **Unlock**.

*(Tip: You can also install the web UI immediately on Android without compiling an APK by opening the Phone Remote URL in Chrome and tapping **Menu → Add to Home screen**.)*
