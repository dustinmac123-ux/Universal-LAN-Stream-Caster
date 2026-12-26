# Code Review Follow-Ups

This document tracks the critical fixes already applied in this working tree and the remaining bugs, security hardening items, and architectural improvements identified during code review.

---

## Completed Critical Fixes

1. **Removed duplicate ~230-line JS block inside `pinSubmitBtn` handler** (`roku_caster.py`): Fixed duplicate event listener registration and double API requests after Phone Remote PIN unlock.
2. **Thread-safe PIN/session auth with FIFO eviction and TTL** (`roku_caster.py`): Guarded `AUTH_TOKENS` and `PIN_FAILURES` with `AUTH_LOCK`, added 24-hour session expiration (`AUTH_TOKEN_TTL_SECONDS`), bounded `PIN_FAILURES`, and replaced `AUTH_TOKENS.clear()` with oldest-token FIFO eviction.
3. **Validated SSDP `LOCATION` and DLNA `controlURL` against LAN IPs + capped XML reads** (`device_backends.py`): Added `validate_lan_http_url()` and `MAX_DISCOVERY_XML_BYTES` (512 KB) to `_query_roku_device_info()`, `discover_rokus()`, `_parse_dlna_device()`, and `_dlna_soap()`.
4. **Fixed HTTP suffix `Range` (`bytes=-N`) and 0-byte file handling** (`roku_caster.py`): `_handle_local_stream()` now serves the last `N` bytes for suffix ranges and returns `416` on range requests against empty files.
5. **Added `HEAD /sub/*` support** (`roku_caster.py`): Subtitle endpoints now respond to `HEAD` probes cleanly.
6. **Guarded `Content-Length` parsing in `/api/capture/chunk`** (`roku_caster.py`): Malformed `Content-Length` headers return `400` instead of raising an unhandled `ValueError`.
7. **Added `--` option terminators before user-supplied paths/URLs** (`roku_caster.py`): Applied to `ffprobe`, `yt-dlp`, and `streamlink` subprocess invocations.
8. **Defined missing `.btn-row` CSS class** (`roku_caster.py`): Fixed flex layout for `#firefoxModal` and the Companion Plugins card.
9. **Added regression tests** (`tests/test_review_fixes.py`).

---

## Remaining Follow-Up Items

### High Priority (Bugs & Security)

- **Persist MV3 service worker stream state in `chrome.storage.session`**
  - *Files:* `extension/background.js`, `extension-firefox/background.js`
  - *Issue:* `tabStreams` and `pendingHeaders` are stored in in-memory `Map`s. Chrome suspends Manifest V3 service workers after ~30 seconds of inactivity, wiping detected streams while a video is still playing.
  - *Recommendation:* Mirror `tabStreams` to `chrome.storage.session` (with a fallback for older Firefox builds) and rehydrate in `GET_STREAMS`.

- **Tighten CORS for browser extensions**
  - *File:* `roku_caster.py` (`_is_allowed_origin`, `_send_cors_headers`)
  - *Issue:* `_is_allowed_origin()` accepts any `chrome-extension://` or `moz-extension://` origin, reflecting `Access-Control-Allow-Origin` for every installed browser extension on the machine.
  - *Recommendation:* Require a locally generated extension API token (paired once from the web UI) or restrict to an explicit allowlist of extension IDs.

- **Scope local filesystem access when `--allow-lan-ui` is enabled**
  - *File:* `roku_caster.py` (`list_local_directory`, `_handle_local_cast`)
  - *Issue:* Authenticated Phone Remote clients can browse `/` and cast any file with a video extension anywhere on disk.
  - *Recommendation:* When the request is not from loopback (`not self._is_loopback_client()`), restrict browsing and casting to configured `media_folders` (or `$HOME` as a fallback).

- **Harden `/api/m3u/parse` and `/proxy/*` against SSRF & redirects**
  - *File:* `roku_caster.py` (`_handle_m3u_parse`, `_handle_proxy`, `validate_http_url`)
  - *Issue:* `validate_http_url()` only checks `http`/`https` scheme and `urllib.request.urlopen()` follows redirects by default, allowing proxying or fetching internal loopback/LAN services.
  - *Recommendation:* Add an optional safe URL opener that resolves target IPs and rejects loopback/link-local/private addresses (including across HTTP redirects) unless explicitly allowed.

---

### Medium Priority (UX & Compatibility)

- **Fix hardcoded "Roku" labels and add Fire TV mode selector in browser extension**
  - *Files:* `extension/popup.js`, `extension-firefox/popup.js`, `extension/popup.html`, `extension-firefox/popup.html`
  - *Issue:* Status messages say `"Sending stream to Roku..."` / `"Enter or scan for your Roku IP first."` even when Chromecast, Apple TV, or Fire TV is selected, and Fire TV ADB vs. DLNA mode cannot be selected.

- **Add Intel QSV support and CPU auto-fallback to `start_live_capture()`**
  - *File:* `roku_caster.py` (`HlsRemuxManager.start_live_capture`)
  - *Issue:* `detect_hw_encoder()` can return `h264_qsv`, which `start_job()` handles, but `start_live_capture()` falls through to `libx264` and lacks hardware-failure fallback to software encoding.

- **Decode non-ASCII `\uXXXX` escapes in VLC Lua JSON parser & support PIN auth**
  - *File:* `vlc-extension/universal_lan_caster.lua` (`json_decode`, `http_request`)
  - *Issue:* `json_decode()` replaces any `\uXXXX` codepoint `>= 128` with `"?"` instead of encoding UTF-8 (corrupting non-ASCII titles/filenames from Python's default `json.dumps`), and `vlc.net.poll(pollfds)` is called without a timeout or error-flag check. Also lacks PIN cookie support if pointing at a remote LAN server.

- **Ensure `install-desktop.sh --service` bootstraps `.venv` before starting systemd**
  - *File:* `install-desktop.sh`
  - *Issue:* If a user runs `./install-desktop.sh --service` before `./start.sh`, `$DIR/.venv/bin/python3` does not exist yet and the systemd unit enters a restart loop. Also consider documenting or making `--allow-lan-ui` opt-in for the service.

---

### Architecture & Testing

- **Remove dead duplicated Roku ECP code from `roku_caster.py`**
  - *File:* `roku_caster.py` (lines ~397–564: `query_roku_device_info`, `discover_rokus`, `detect_native_roku_app`, `_roku_post`, `launch_native_roku_app`, `cast_to_roku`, `send_roku_keypress`, `ALLOWED_ROKU_KEYS`, `ROKU_NATIVE_APPS`)
  - *Issue:* Duplicated from `device_backends.py` and already out of sync (e.g., missing the AirPlay fallback).

- **Split monolithic `roku_caster.py`**
  - *Recommendation:* Extract the ~2,000-line inline `HTML_PAGE` into static `web/` assets (enabling JS/CSS linting) and split backend modules (`hls_manager.py`, `extractors.py`, `media_library.py`, `server.py`).

- **Deduplicate `extension/` and `extension-firefox/`**
  - *Issue:* `background.js`, `popup.js`, and `popup.html` are identical across both directories; only `manifest.json` differs. Use a shared source directory or small build script to prevent drift.

- **Store `media_library` separately from `state.json`**
  - *File:* `state_store.py`
  - *Issue:* Every history, favorite, or queue mutation rewrites up to 3,000 `media_library` entries to disk. Splitting `media_library.json` from `state.json` avoids unnecessary I/O.

- **Expand unit test coverage**
  - *Recommendation:* Add unit tests for `srt_to_vtt`, `parse_m3u_playlist`, `clean_media_title`, `classify_media_category`, `StateStore`, and mocked `device_backends` dispatchers.
