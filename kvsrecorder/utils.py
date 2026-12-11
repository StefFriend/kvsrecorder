"""Small shared helpers: hashing, sizes, durations and timestamps."""

from __future__ import annotations

import datetime as _dt
import hashlib
import os

HASH_CHUNK = 1024 * 1024


def sha256_file(path: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(HASH_CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def human_size(n_bytes: int) -> str:
    if n_bytes < 1024:
        return f"{n_bytes} B"
    if n_bytes < 1024 ** 2:
        return f"{n_bytes / 1024:.2f} KB"
    if n_bytes < 1024 ** 3:
        return f"{n_bytes / 1024 ** 2:.2f} MB"
    return f"{n_bytes / 1024 ** 3:.2f} GB"


def format_duration(seconds: float, milliseconds: bool = True) -> str:
    """``HH:MM:SS.mmm`` (or ``HH:MM:SS``)."""
    if seconds < 0:
        seconds = 0.0
    total_ms = int(round(seconds * 1000))
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    if milliseconds:
        return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"
    return f"{h:02d}:{m:02d}:{s:02d}"


def now_local() -> _dt.datetime:
    """Timezone-aware local time."""
    return _dt.datetime.now().astimezone()


def format_timestamp(ts: _dt.datetime) -> str:
    """``YYYY-MM-DD HH:MM:SS.mmm +HHMM`` with explicit UTC offset."""
    if ts.tzinfo is None:
        ts = ts.astimezone()
    return ts.strftime("%Y-%m-%d %H:%M:%S.") + f"{ts.microsecond // 1000:03d} " + ts.strftime("%z")


def format_timestamp_utc(ts: _dt.datetime) -> str:
    utc = ts.astimezone(_dt.timezone.utc)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"
