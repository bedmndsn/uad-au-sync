#!/bin/sh
set -eu

# Installs uad-au-sync into the current user's Python environment.
# This script is location-independent (you can run it from any directory).

PROJECT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)

python3 -m pip install --user --upgrade "$PROJECT_DIR"

echo ""
echo "Installed uad-au-sync." 

echo "" 
echo "If 'uad-au-sync' is not found:" 
python3 - <<'PY'
import site
from pathlib import Path

user_bin = Path(site.getuserbase()) / 'bin'
print('Add this to your PATH (zsh):')
print(f"  echo 'export PATH=\"{user_bin}:$PATH\"' >> ~/.zprofile")
print('Then restart your terminal.')
print('')
print('Or use the standalone installer which copies to ~/bin:')
print('  ./scripts/install-standalone.sh')
PY
