#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

if [ ! -d ".venv" ]; then
  echo "Creating virtual environment..."
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip >/dev/null
  .venv/bin/pip install -r requirements.txt
fi

# Open browser automatically after a short delay if a desktop session is active
if command -v xdg-open >/dev/null 2>&1; then
  (sleep 1.2 && xdg-open "http://localhost:8088" >/dev/null 2>&1) &
elif command -v open >/dev/null 2>&1; then
  (sleep 1.2 && open "http://localhost:8088" >/dev/null 2>&1) &
fi

exec .venv/bin/python3 roku_caster.py "$@"
