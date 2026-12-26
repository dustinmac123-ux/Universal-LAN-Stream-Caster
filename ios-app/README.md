# Universal LAN Stream Caster — iPhone / iOS App

Native **Swift + SwiftUI** companion app for iOS 16+.

## Features
- Connects to your local Universal LAN Stream Caster server over HTTP (`:8088`) or self-signed LAN HTTPS (`--https`, `:8443`) with 4-digit PIN cookie authentication.
- Configured with `NSLocalNetworkUsageDescription` and `NSAllowsLocalNetworking = true` in `Info.plist` for seamless iOS local-network access.
- Supports **Roku**, **Chromecast**, **Apple TV**, and **Fire TV** with LAN auto-discovery, Quick Cast URL, and a native physical-style remote (purple Roku cross D-Pad, Power, Back, Home, playback controls, Volume/Mute, Roku channel shortcuts, and Roku keyboard text input).

## Build & Install (Xcode on macOS)
1. Open **Xcode 15+** on macOS → **File → New → Project → iOS App** (SwiftUI), or open `ios-app/Package.swift`.
2. Add the files in `ios-app/UniversalLANCaster/` (`UniversalLANCasterApp.swift`, `CasterApiClient.swift`, `ContentView.swift`, and `Info.plist` local-network keys) to your app target.
3. Select your connected iPhone and click **Run** (⌘R).
4. Start the server on your computer with Phone Remote enabled:
   ```bash
   ./start.sh --allow-lan-ui
   # or with encrypted HTTPS:
   ./start.sh --allow-lan-ui --https
   ```
5. Enter the server URL and 4-digit PIN in the app and tap **Unlock**.

*(Tip: You can also install the full web UI immediately on any iPhone without Xcode by opening the Phone Remote URL in Safari and tapping **Share → Add to Home Screen**.)*
