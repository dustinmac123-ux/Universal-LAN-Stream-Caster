#!/usr/bin/env bash
# Installs a Linux / Steam Deck desktop shortcut and optional systemd --user background service.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_DIR="${HOME}/.local/share/applications"
SERVICE_DIR="${HOME}/.config/systemd/user"

mkdir -p "$DESKTOP_DIR" "$SERVICE_DIR"

cat > "$DESKTOP_DIR/universal-lan-caster.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Universal LAN Stream Caster
Comment=Cast videos to Roku, Chromecast, Apple TV, and Fire TV
Exec=/usr/bin/env bash -c 'cd "$DIR" && ./start.sh'
Icon=$DIR/static/icon.svg
Terminal=false
Categories=AudioVideo;Video;Network;
EOF
chmod +x "$DESKTOP_DIR/universal-lan-caster.desktop"
echo "Installed desktop launcher: $DESKTOP_DIR/universal-lan-caster.desktop"

if [ "${1:-}" = "--service" ]; then
  cat > "$SERVICE_DIR/universal-lan-caster.service" <<EOF
[Unit]
Description=Universal LAN Stream Caster
After=network-online.target

[Service]
Type=simple
WorkingDirectory=$DIR
ExecStart=$DIR/.venv/bin/python3 $DIR/roku_caster.py --allow-lan-ui
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF
  systemctl --user daemon-reload
  systemctl --user enable --now universal-lan-caster.service
  echo "Enabled and started systemd user service: universal-lan-caster.service"
  echo "Check logs & Phone Remote PIN with: journalctl --user -u universal-lan-caster.service -n 20"
else
  echo "Tip: Run './install-desktop.sh --service' to also auto-start in the background on login."
fi
