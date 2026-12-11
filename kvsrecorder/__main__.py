"""Allow ``python -m kvsrecorder``."""

from kvsrecorder.app import main

if __name__ == "__main__":
    raise SystemExit(main())
