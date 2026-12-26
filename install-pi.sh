#!/usr/bin/env bash
# Raspberry Pi / ARM Linux headless appliance installer for Universal LAN Stream Caster.
# Sets up system dependencies, Python .venv, and an always-on systemd service with
# Phone Remote (--allow-lan-ui --https) so your Pi acts as a 24/7 home casting hub.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

PORT="8088"
HTTPS_PORT="8443"
USE_HTTPS="1"
CUSTOM_PIN=""
INSTALL_SERVICE="1"

usage() {
  cat <<EOF
Usage: ./install-pi.sh [options]

Options:
  --port PORT         HTTP port for TV media streams (default: 8088)
  --https-port PORT   HTTPS port for Phone Remote UI (default: 8443)
  --no-https          Disable optional TLS 1.2+ HTTPS listener
  --pin PIN           Set a fixed numeric PIN (4-8 digits) instead of random PIN on boot
  --no-service        Install dependencies and .venv only (skip systemd auto-start)
  -h, --help          Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port)
      PORT="${2:-}"
      shift 2
      ;;
    --https-port)
      HTTPS_PORT="${2:-}"
      shift 2
      ;;
    --no-https)
      USE_HTTPS="0"
      shift
      ;;
    --pin)
      CUSTOM_PIN="${2:-}"
      shift 2
      ;;
    --no-service)
      INSTALL_SERVICE="0"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

# Validate numeric inputs so systemd unit generation is strictly safe
if ! [[ "$PORT" =~ ^[0-9]{2,5}$ ]] || (( PORT < 1024 || PORT > 65535 )); then
  echo "Error: --port must be a number between 1024 and 65535." >&2
  exit 1
fi
if ! [[ "$HTTPS_PORT" =~ ^[0-9]{2,5}$ ]] || (( HTTPS_PORT < 1024 || HTTPS_PORT > 65535 )); then
  echo "Error: --https-port must be a number between 1024 and 65535." >&2
  exit 1
fi
if [[ -n "$CUSTOM_PIN" ]] && ! [[ "$CUSTOM_PIN" =~ ^[0-9]{4,8}$ ]]; then
  echo "Error: --pin must be 4 to 8 digits." >&2
  exit 1
fi

ARCH="$(uname -m)"
echo "==> Universal LAN Stream Caster — Raspberry Pi / ARM Installer (${ARCH})"

# 1. Install OS packages on Debian / Raspberry Pi OS / Ubuntu
if command -v apt-get >/dev/null 2>&1; then
  echo "==> Installing system dependencies via apt-get (python3-venv, ffmpeg, openssl, avahi-utils)..."
  sudo apt-get update -qq
  sudo apt-get install -y --no-install-recommends \
    python3 python3-venv python3-pip ffmpeg openssl avahi-utils ca-certificates
else
  echo "Note: apt-get not found; make sure python3, python3-venv, ffmpeg, and openssl are installed."
fi

# 2. Create Python virtual environment with binary wheel preference (faster on ARM)
if [[ ! -d "$DIR/.venv" ]]; then
  echo "==> Creating Python virtual environment in $DIR/.venv ..."
  python3 -m venv "$DIR/.venv"
fi
echo "==> Installing Python dependencies..."
"$DIR/.venv/bin/pip" install --upgrade pip >/dev/null
"$DIR/.venv/bin/pip" install --prefer-binary -r "$DIR/requirements.txt"

# Build caster.py CLI args
CASTER_ARGS="--host 0.0.0.0 --port ${PORT} --allow-lan-ui"
if [[ "$USE_HTTPS" == "1" ]]; then
  CASTER_ARGS="${CASTER_ARGS} --https --https-port ${HTTPS_PORT}"
fi
if [[ -n "$CUSTOM_PIN" ]]; then
  CASTER_ARGS="${CASTER_ARGS} --pin ${CUSTOM_PIN}"
fi

# 3. Install always-on systemd service (runs as current user, starts on boot)
if [[ "$INSTALL_SERVICE" == "1" ]]; then
  if ! command -v systemctl >/dev/null 2>&1; then
    echo "Warning: systemctl not found; skipping service installation."
  else
    RUN_USER="${USER:-$(id -un)}"
    SERVICE_FILE="/etc/systemd/system/universal-lan-caster.service"
    echo "==> Installing systemd service at ${SERVICE_FILE} (running as ${RUN_USER})..."
    sudo tee "$SERVICE_FILE" >/dev/null <<EOF
[Unit]
Description=Universal LAN Stream Caster (Self-Hosted TV Casting Hub)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${RUN_USER}
WorkingDirectory=${DIR}
ExecStart=${DIR}/.venv/bin/python3 -u ${DIR}/caster.py ${CASTER_ARGS}
Restart=on-failure
RestartSec=4
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF
    sudo systemctl daemon-reload
    sudo systemctl enable --now universal-lan-caster.service
    echo "==> Service enabled and started!"
  fi
fi

LAN_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
LAN_IP="${LAN_IP:-<your-pi-ip>}"

echo ""
echo "================================================================"
echo "  Universal LAN Stream Caster is ready on your Raspberry Pi!"
echo "================================================================"
echo "  HTTP URL  : http://${LAN_IP}:${PORT}"
if [[ "$USE_HTTPS" == "1" ]]; then
  echo "  HTTPS URL : https://${LAN_IP}:${HTTPS_PORT}"
fi
if [[ -n "$CUSTOM_PIN" ]]; then
  echo "  Phone PIN : ${CUSTOM_PIN}"
else
  echo "  Phone PIN : Run 'sudo journalctl -u universal-lan-caster -n 30' to view your startup PIN"
fi
echo ""
echo "  Hardware encoder check:"
if [[ -e /dev/video11 ]]; then
  echo "    Raspberry Pi V4L2 M2M (/dev/video11) detected — h264_v4l2m2m enabled!"
else
  echo "    Using fast multi-core ARM libx264 (default on Raspberry Pi 5)."
fi
echo "================================================================"
