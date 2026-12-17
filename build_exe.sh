#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if ! command -v pyinstaller >/dev/null 2>&1; then
    echo "[ERROR] PyInstaller tidak ditemukan. Pasang dengan: pip install pyinstaller" >&2
    exit 1
fi

if [[ ! -f "certs/SectigoPublicServerAuthenticationCAOVR36.pem" ]]; then
    echo "[ERROR] Sertifikat certs/SectigoPublicServerAuthenticationCAOVR36.pem tidak ditemukan." >&2
    exit 1
fi

pyinstaller \
    --noconfirm \
    --clean \
    --onefile \
    --windowed \
    --name "ITS-IPD-Auto-Submit" \
    --add-data "certs/SectigoPublicServerAuthenticationCAOVR36.pem:certs" \
    gui_app.py

echo "[+] Build selesai: dist/ITS-IPD-Auto-Submit"
