"""PyInstaller entry point for the standalone ScreenSight.exe."""

from __future__ import annotations

import sys

from screensight.app import main

if __name__ == "__main__":
    sys.exit(main())
