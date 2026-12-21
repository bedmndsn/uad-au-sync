#!/bin/zsh
# Double-click launcher for the uad-au-sync GUI.
# Prefers a python3 that can actually import tkinter, instead of assuming
# Apple's /usr/bin/python3 (which is only a stub prompting to install the
# Xcode Command Line Tools when they are not present).

cd "$(dirname "$0")" || exit 1

candidates=()
path_python="$(command -v python3 2>/dev/null)"
[ -n "$path_python" ] && candidates+=("$path_python")
candidates+=(/usr/local/bin/python3 /opt/homebrew/bin/python3)
# Only try Apple's python3 when the developer tools behind it are installed,
# so double-clicking never triggers a surprise Command Line Tools install.
if xcode-select -p >/dev/null 2>&1; then
  candidates+=(/usr/bin/python3)
fi

tried=""
for py in "${candidates[@]}"; do
  [ -x "$py" ] || continue
  case " $tried " in
    *" $py "*) continue ;;
  esac
  tried="$tried $py"
  if "$py" -c 'import tkinter' >/dev/null 2>&1; then
    exec "$py" uad-au-sync-gui.py "$@"
  fi
done

echo "UAD Sync could not start because no Python 3 with Tkinter was found."
echo "Install Python from python.org (its macOS build bundles Tk), then"
echo "double-click Start UAD Sync again."
echo
read -k 1 "?Press any key to close this window."
echo
exit 1
