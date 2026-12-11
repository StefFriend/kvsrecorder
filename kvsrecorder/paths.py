"""Filesystem locations that also work inside a frozen (PyInstaller) app.

A packaged app must never rely on the current working directory: on macOS
the cwd of an .app is ``/`` (read-only) and on Windows it is wherever the
shortcut points to.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from kvsrecorder import APP_NAME


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path:
    """Directory holding bundled resources (PyInstaller) or the source tree."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def documents_dir() -> Path:
    home = Path.home()
    for candidate in (home / "Documents", home / "Documenti"):
        if candidate.is_dir():
            return candidate
    return home


def default_output_dir() -> Path:
    return documents_dir() / APP_NAME


def unique_stem(directory: Path, stem: str, extensions: list[str]) -> str:
    """Return ``stem`` or ``stem_N`` so that no ``stem.<ext>`` already exists.

    Recordings must never overwrite earlier evidence, even when two sessions
    start within the same second.
    """
    candidate = stem
    n = 1
    while any((directory / f"{candidate}{suffix}").exists() for suffix in extensions):
        n += 1
        candidate = f"{stem}_{n}"
    return candidate


def open_in_file_manager(path: str | os.PathLike) -> bool:
    import subprocess

    path = str(path)
    if not os.path.exists(path):
        return False
    try:
        if sys.platform == "win32":
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return True
    except OSError:
        return False
