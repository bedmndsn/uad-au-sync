#!/bin/sh
set -eu

SRC_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
SRC="$SRC_DIR/uad-au-sync.py"
DEST_DIR="$HOME/bin"
DEST="$DEST_DIR/uad-au-sync"

mkdir -p "$DEST_DIR"
cp "$SRC" "$DEST"
chmod +x "$DEST"

echo "Installed: $DEST"
echo "If 'uad-au-sync' is not found, ensure ~/bin is on PATH."
