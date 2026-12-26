#!/usr/bin/env bash
# Installs the Universal LAN Stream Caster extension for VLC Media Player.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$SCRIPT_DIR/universal_lan_caster.lua"

if [[ ! -f "$SRC" ]]; then
  echo "Error: $SRC not found." >&2
  exit 1
fi

installed_any=0

install_to() {
  local target_dir="$1"
  mkdir -p "$target_dir"
  cp "$SRC" "$target_dir/universal_lan_caster.lua"
  echo "Installed VLC extension to: $target_dir/universal_lan_caster.lua"
  installed_any=1
}

if [[ "$(uname -s)" == "Darwin" ]]; then
  install_to "$HOME/Library/Application Support/org.videolan.vlc/lua/extensions"
else
  # Standard Linux VLC
  install_to "$HOME/.local/share/vlc/lua/extensions"
  # Flatpak VLC (common on Steam Deck / Fedora / Ubuntu)
  if [[ -d "$HOME/.var/app/org.videolan.VLC" ]] || command -v flatpak >/dev/null 2>&1; then
    install_to "$HOME/.var/app/org.videolan.VLC/data/vlc/lua/extensions"
  fi
fi

if [[ "$installed_any" -eq 1 ]]; then
  echo ""
  echo "Restart VLC, then open: View -> Universal LAN Stream Caster"
fi
