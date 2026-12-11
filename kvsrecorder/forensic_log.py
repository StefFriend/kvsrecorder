"""Per-file recording logs (chain-of-custody record).

A log is written when the recording starts (status ``IN PROGRESS``) and is
rewritten in full when it stops, with the final size, SHA-256, durations
and the FFmpeg outcome. Earlier versions patched the start-time log with
string replacements, which could leave a hash computed on a partially
written file in the final log.
"""

from __future__ import annotations

import getpass
import platform
import re
import socket
import sys
from dataclasses import dataclass, field
from pathlib import Path

from kvsrecorder import APP_NAME, APP_VERSION
from kvsrecorder.utils import (
    format_duration,
    format_timestamp,
    format_timestamp_utc,
    human_size,
    now_local,
    sha256_file,
)

LOG_SUFFIX = "_log.txt"
_HASH_LINE = re.compile(r"^SHA-256:\s*([0-9a-fA-F]{64})\s*$", re.MULTILINE)


def log_path_for(audio_path: str | Path) -> Path:
    p = Path(audio_path)
    return p.with_name(p.stem + LOG_SUFFIX)


@dataclass
class LogData:
    audio_path: str
    start: object                       # aware datetime
    device_name: str
    host_api: str
    device_index: int | None
    samplerate: int
    channels: int
    capture_format: str
    container: str
    codec_label: str
    encoder: str
    bit_depth: str
    bitrate: str
    ffmpeg_path: str
    ffmpeg_version: str
    ffmpeg_command: str
    end: object | None = None
    frames_captured: int = 0
    input_overflows: int = 0
    ffmpeg_returncode: int | None = None
    ffmpeg_messages: list[str] = field(default_factory=list)
    sha256: str | None = None
    size_bytes: int | None = None
    status: str = "IN PROGRESS"


def _system_lines() -> list[str]:
    try:
        user = getpass.getuser()
    except Exception:
        user = "unknown"
    return [
        f"Operating System: {platform.platform()}",
        f"Machine: {platform.machine()}",
        f"Host Name: {socket.gethostname()}",
        f"User: {user}",
        f"Python: {sys.version.split()[0]}",
        f"Software: {APP_NAME} v{APP_VERSION}",
    ]


def render(data: LogData) -> str:
    p = Path(data.audio_path)
    size = (f"{data.size_bytes} bytes ({human_size(data.size_bytes)})"
            if data.size_bytes is not None else "pending")
    end = format_timestamp(data.end) if data.end else "In progress"
    end_utc = format_timestamp_utc(data.end) if data.end else "In progress"
    wall = format_duration((data.end - data.start).total_seconds()) if data.end else "In progress"
    audio_dur = (format_duration(data.frames_captured / data.samplerate)
                 if data.end and data.samplerate else "In progress")
    rc = "running" if data.ffmpeg_returncode is None else str(data.ffmpeg_returncode)
    messages = "\n".join(data.ffmpeg_messages) if data.ffmpeg_messages else "(none)"

    lines = [
        f"{APP_NAME} v{APP_VERSION} - RECORDING LOG",
        "=" * 60,
        f"Status: {data.status}",
        "",
        "File",
        "-" * 60,
        f"File Name: {p.name}",
        f"File Path: {p}",
        f"File Size: {size}",
        f"SHA-256: {data.sha256 or 'pending'}",
        "",
        "Recording Session",
        "-" * 60,
        f"Start (local): {format_timestamp(data.start)}",
        f"Start (UTC): {format_timestamp_utc(data.start)}",
        f"End (local): {end}",
        f"End (UTC): {end_utc}",
        f"Wall-clock Duration: {wall}",
        f"Captured Audio Duration: {audio_dur}",
        f"Captured Frames: {data.frames_captured if data.end else 'In progress'}",
        f"Input Overflows (lost buffers): {data.input_overflows if data.end else 'In progress'}",
        "",
        "Audio Input",
        "-" * 60,
        f"Device: {data.device_name}",
        f"Host API: {data.host_api}",
        f"Device Index: {data.device_index if data.device_index is not None else 'default'}",
        f"Sample Rate: {data.samplerate} Hz",
        f"Channels: {data.channels}",
        f"Capture Sample Format: {data.capture_format}",
        "",
        "Encoding",
        "-" * 60,
        f"Container: {data.container}",
        f"Codec: {data.codec_label} ({data.encoder})",
        f"Bit Depth: {data.bit_depth}",
        f"Bitrate: {data.bitrate}",
        f"FFmpeg Executable: {data.ffmpeg_path}",
        f"FFmpeg Version: {data.ffmpeg_version}",
        f"FFmpeg Exit Code: {rc}",
        "FFmpeg Command:",
        f"  {data.ffmpeg_command}",
        "FFmpeg Messages:",
        messages,
        "",
        "System",
        "-" * 60,
        *_system_lines(),
        "",
        f"Log Written (local): {format_timestamp(now_local())}",
        "",
    ]
    return "\n".join(lines)


def write(log_path: str | Path, data: LogData) -> None:
    Path(log_path).write_text(render(data), encoding="utf-8")


def finalize(log_path: str | Path, data: LogData) -> None:
    """Hash the final file and rewrite the whole log."""
    audio = Path(data.audio_path)
    if audio.exists() and audio.stat().st_size > 0:
        data.size_bytes = audio.stat().st_size
        data.sha256 = sha256_file(audio)
        ok = data.ffmpeg_returncode in (0, None)
        data.status = "COMPLETED" if ok else "COMPLETED WITH FFMPEG ERRORS"
        if data.input_overflows:
            data.status += f" - WARNING: {data.input_overflows} input overflow(s)"
    else:
        data.size_bytes = audio.stat().st_size if audio.exists() else None
        data.sha256 = "not available (file missing or empty)"
        data.status = "FAILED"
    write(log_path, data)


# --------------------------------------------------------------------------
# Integrity verification
# --------------------------------------------------------------------------

@dataclass
class VerifyResult:
    audio_path: str
    log_path: str | None
    expected: str | None
    actual: str

    @property
    def matches(self) -> bool | None:
        if not self.expected:
            return None
        return self.expected.lower() == self.actual.lower()


def expected_hash_from_log(log_path: str | Path) -> str | None:
    text = Path(log_path).read_text(encoding="utf-8", errors="replace")
    m = _HASH_LINE.search(text)
    if m:
        return m.group(1)
    # Logs written by KVSrecorder <= 1.0.x
    m = re.search(r"^File Hash \(SHA-256\):\s*([0-9a-fA-F]{64})\s*$", text, re.MULTILINE)
    return m.group(1) if m else None


def find_log(audio_path: str | Path) -> Path | None:
    p = Path(audio_path)
    for cand in (log_path_for(p), p.with_name(p.stem + "_log")):  # new, legacy
        if cand.is_file():
            return cand
    return None


def verify(audio_path: str | Path) -> VerifyResult:
    actual = sha256_file(audio_path)
    log = find_log(audio_path)
    expected = expected_hash_from_log(log) if log else None
    return VerifyResult(str(audio_path), str(log) if log else None, expected, actual)
