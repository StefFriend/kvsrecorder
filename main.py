"""KVSrecorder launcher.

Kept at the repository root so that ``python main.py`` keeps working and
PyInstaller has a simple entry script. The application lives in the
``kvsrecorder`` package.
"""

from kvsrecorder.app import main

if __name__ == "__main__":
    raise SystemExit(main())
