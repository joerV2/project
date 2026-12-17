#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Venv is container-local; the mounted project remains read-only.
VENV=/home/container/.bogush-venv
if [ ! -x "$VENV/bin/python" ]; then python -m venv "$VENV"; fi
STAMP="$VENV/.requirements-sha256"
HASH=$(sha256sum "$ROOT/requirements.txt" | cut -d' ' -f1)
if [ ! -f "$STAMP" ] || [ "$(cat "$STAMP")" != "$HASH" ]; then
  "$VENV/bin/python" -m pip install -r "$ROOT/requirements.txt"
  printf '%s' "$HASH" > "$STAMP"
fi
export PYTHONDONTWRITEBYTECODE=1
exec "$VENV/bin/python" "$ROOT/start.py"
