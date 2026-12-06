#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$PREFIX/bin"
cp "$SCRIPT_DIR/on" "$PREFIX/bin/on"
chmod 700 "$PREFIX/bin/on"
echo "Installed the SERAPH Z SLIM 'on' command."
echo "Run: on"
