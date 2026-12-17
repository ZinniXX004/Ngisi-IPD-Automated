#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if command -v python3 >/dev/null 2>&1; then
    exec python3 gui_app.py
elif command -v python >/dev/null 2>&1; then
    exec python gui_app.py
else
    echo "[ERROR] Python 3.10+ tidak ditemukan di PATH." >&2
    exit 1
fi
