# Contributing to Universal LAN Stream Caster

Thanks for your interest in contributing! Pull requests, bug reports, device compatibility fixes, UI improvements, and documentation updates are all welcome during the Public Beta and beyond.

## Getting Started

1. Fork the repository and clone your fork:
   ```bash
   git clone https://github.com/<your-username>/Universal-LAN-Stream-Caster.git
   cd Universal-LAN-Stream-Caster
   ```
2. Create a feature or fix branch from `main`:
   ```bash
   git checkout -b fix/my-improvement
   ```
3. Launch locally (creates `.venv` and installs dependencies automatically):
   ```bash
   ./start.sh
   ```

## Running Tests & Checks

Before opening a pull request, please run the automated test suite and syntax checks:

```bash
# Run all unit, security, and extension tests
.venv/bin/python -m unittest discover -s tests -v

# Syntax checks
.venv/bin/python -m py_compile caster.py hls_manager.py roku_caster.py device_backends.py state_store.py tests/*.py
luac -p vlc-extension/universal_lan_caster.lua
bash -n start.sh install-desktop.sh vlc-extension/install-vlc-extension.sh
```

## Guidelines

- **Keep PRs focused:** One logical fix or feature per PR makes review fast and easy.
- **Add tests for bug & security fixes:** Write a failing test that reproduces the issue first, then verify it passes with your fix.
- **Respect the security model:**
  - Keep control/file-browsing APIs (`/api/*`) protected by `_require_control_access()`, `Host`/`Origin` validation, and `Content-Type: application/json` enforcement.
  - Keep casting/discovery targets restricted to private/local LAN IP addresses.
  - Avoid introducing external web frameworks — the server intentionally runs on Python's standard library.
- **Update docs when needed:** If you add a CLI flag, API endpoint, or device setup note, update `README.md`.

## Reporting Security Issues

If you discover a security vulnerability, please **do not** post exploit details in a public issue. Reach out privately via GitHub Security Advisories or direct contact with the maintainer so we can verify and patch it before public disclosure.
