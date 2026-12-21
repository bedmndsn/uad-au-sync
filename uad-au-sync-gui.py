#!/usr/bin/env python3
"""Launch the uad-au-sync GUI straight from a source checkout.

Usage: python3 uad-au-sync-gui.py [path-to-UADSystemProfile.txt]

With no argument the GUI checks the Desktop for UADSystemProfile.txt.
The profile header is ignored and the profile is never uploaded or logged.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from uad_au_sync.gui import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
