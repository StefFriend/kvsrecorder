"""FFmpeg integration: discovery, capability probing, command building,
media inspection and decoding.

Discovery order (first hit wins):

1. ``KVSRECORDER_FFMPEG`` environment variable (explicit override);
2. the FFmpeg shipped with the app (``imageio-ffmpeg`` binary, bundled in
   the Windows/macOS releases, so results are reproducible across machines);
3. ``ffmpeg`` on PATH;
4. common install locations (Homebrew), because macOS GUI apps do not
   inherit the shell PATH.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np

from kvsrecorder.formats import FFMPEG_RAW_INPUT, CodecOption
from kvsrecorder.paths import bundle_dir


class FFmpegNotFound(RuntimeError):
    pass


def _no_window_kwargs() -> dict:
    """Prevent a console window from flashing on Windows for every call."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}  # type: ignore[attr-defined]
    return {}


POPEN_KWARGS = _no_window_kwargs()


def _bundled_candidates() -> list[Path]:
    candidates: list[Path] = []
    try:
        import imageio_ffmpeg  # noqa: WPS433

        candidates.append(Path(imageio_ffmpeg.get_ffmpeg_exe()))
    except Exception:  # package missing or binary not shipped
        pass
    bin_dir = bundle_dir() / "imageio_ffmpeg" / "binaries"
    if bin_dir.is_dir():
        candidates += sorted(p for p in bin_dir.iterdir() if p.name.startswith("ffmpeg"))
    return candidates


@lru_cache(maxsize=1)
def find_ffmpeg() -> str:
    override = os.environ.get("KVSRECORDER_FFMPEG")
    if override and Path(override).is_file():
        return override
    for cand in _bundled_candidates():
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    on_path = shutil.which("ffmpeg")
    if on_path:
        return on_path
    for cand in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    raise FFmpegNotFound(
        "FFmpeg was not found. Install FFmpeg or set the KVSRECORDER_FFMPEG "
        "environment variable to the path of the ffmpeg executable."
    )


def _run(args: list[str], timeout: float = 15) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        timeout=timeout,
        **POPEN_KWARGS,
    )


@lru_cache(maxsize=4)
def ffmpeg_version(exe: str | None = None) -> str:
    exe = exe or find_ffmpeg()
    try:
        out = _run([exe, "-hide_banner", "-version"]).stdout.decode("utf-8", "replace")
        return out.splitlines()[0].strip() if out else "unknown"
    except Exception as exc:  # pragma: no cover - defensive
        return f"unknown ({exc})"


_ENCODER_LINE = re.compile(r"^\s*A[.A-Z]{5}\s+(\S+)", re.MULTILINE)


@lru_cache(maxsize=4)
def available_encoders(exe: str | None = None) -> frozenset[str]:
    exe = exe or find_ffmpeg()
    out = _run([exe, "-hide_banner", "-encoders"]).stdout.decode("utf-8", "replace")
    return frozenset(_ENCODER_LINE.findall(out))


def build_encode_command(
    exe: str,
    output_path: str,
    codec: CodecOption,
    bitrate: str | None,
    samplerate: int,
    channels: int,
    capture_format: str,
) -> list[str]:
    """FFmpeg command reading raw PCM from stdin and writing ``output_path``.

    ``-nostats``/``-loglevel warning`` keep stderr quiet: an undrained,
    chatty stderr pipe fills up after a few minutes and stalls FFmpeg.
    ``-n`` refuses to overwrite an existing file.
    """
    return [
        exe,
        "-hide_banner", "-nostats", "-loglevel", "warning", "-n",
        "-f", FFMPEG_RAW_INPUT[capture_format],
        "-ar", str(samplerate),
        "-ac", str(channels),
        "-i", "pipe:0",
        *codec.output_args(bitrate),
        output_path,
    ]


def command_to_string(cmd: list[str]) -> str:
    """Shell-like rendering of a command, quoting arguments with spaces."""
    def q(a: str) -> str:
        return f'"{a}"' if (" " in a or not a) else a
    return " ".join(q(a) for a in cmd)


# --------------------------------------------------------------------------
# Media inspection
# --------------------------------------------------------------------------

_LOSSY = {"mp3", "aac", "vorbis", "opus", "mp2", "wmav2", "amr_nb", "amr_wb"}
_PCM_DEPTH = {
    "pcm_u8": "8-bit", "pcm_s8": "8-bit",
    "pcm_s16le": "16-bit", "pcm_s16be": "16-bit",
    "pcm_s24le": "24-bit", "pcm_s24be": "24-bit",
    "pcm_s32le": "32-bit", "pcm_s32be": "32-bit",
    "pcm_f32le": "32-bit float", "pcm_f32be": "32-bit float",
    "pcm_f64le": "64-bit float",
    "pcm_alaw": "8-bit (G.711 A-law)", "pcm_mulaw": "8-bit (G.711 µ-law)",
}

_INPUT_RE = re.compile(r"^Input #0, ([^,]+(?:,[^,]+)*?), from ", re.MULTILINE)
_DURATION_RE = re.compile(
    r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)(?:, start: [-\d.]+)?, bitrate: (\d+|N/A)"
)
_STREAM_RE = re.compile(r"^\s*(Stream #0:\d+\S*: Audio: (.+))$", re.MULTILINE)


@dataclass
class MediaInfo:
    container: str = "unknown"
    codec: str = "unknown"
    codec_detail: str = ""
    sample_rate: int = 0
    channel_layout: str = "unknown"
    channels: int = 0
    sample_format: str = "unknown"
    bit_depth: str = "unknown"
    bitrate: str = "N/A"
    duration_s: float = 0.0
    stream_line: str = ""
    tags: dict[str, str] = field(default_factory=dict)


def parse_media_info(stderr_text: str) -> MediaInfo:
    """Parse the banner printed by ``ffmpeg -i <file>``."""
    info = MediaInfo()
    m = _INPUT_RE.search(stderr_text)
    if m:
        info.container = m.group(1).strip()
    m = _DURATION_RE.search(stderr_text)
    if m:
        h, mi, s, br = m.groups()
        info.duration_s = int(h) * 3600 + int(mi) * 60 + float(s)
        if br != "N/A":
            info.bitrate = f"{br} kb/s"
    m = _STREAM_RE.search(stderr_text)
    if m:
        # Token based: newer FFmpeg versions append fields (e.g. ", start 0.02").
        info.stream_line = m.group(1).strip()
        tokens = [t.strip() for t in m.group(2).split(", ")]
        info.codec_detail = tokens[0]
        info.codec = tokens[0].split(" ")[0]
        hz = next((i for i, t in enumerate(tokens) if re.fullmatch(r"\d+ Hz", t)), None)
        if hz is not None:
            info.sample_rate = int(tokens[hz].split()[0])
            rest = tokens[hz + 1:]
            if rest:
                info.channel_layout = rest[0]
                info.channels = {"mono": 1, "stereo": 2}.get(rest[0], 0)
                if not info.channels:
                    ch = re.match(r"(\d+) channels", rest[0])
                    info.channels = int(ch.group(1)) if ch else 0
            if len(rest) > 1:
                info.sample_format = rest[1]
            for t in rest[2:]:
                br = re.match(r"(\d+) kb/s", t)
                if br:
                    info.bitrate = f"{br.group(1)} kb/s"
                    break
        info.bit_depth = _bit_depth(info.codec, info.sample_format)
    for tag, value in re.findall(r"^\s{4,}(\w+)\s*: (.*)$", stderr_text, re.MULTILINE):
        if tag.lower() not in ("duration", "stream"):
            info.tags.setdefault(tag, value.strip())
    return info


def _bit_depth(codec: str, sample_fmt: str) -> str:
    if codec in _PCM_DEPTH:
        return _PCM_DEPTH[codec]
    if codec in _LOSSY:
        return "n/a (lossy)"
    bits = re.search(r"\((\d+) bit\)", sample_fmt)
    if bits:
        return f"{bits.group(1)}-bit"
    base = sample_fmt.rstrip("p")
    return {"u8": "8-bit", "s16": "16-bit", "s32": "32-bit", "flt": "32-bit float",
            "dbl": "64-bit float"}.get(base, sample_fmt)


def probe(path: str, exe: str | None = None) -> MediaInfo:
    exe = exe or find_ffmpeg()
    proc = _run([exe, "-hide_banner", "-i", path], timeout=30)
    return parse_media_info(proc.stderr.decode("utf-8", "replace"))


def decode_mono_float32(path: str, exe: str | None = None) -> np.ndarray:
    """Decode any audio file to mono float32 at its native sample rate."""
    exe = exe or find_ffmpeg()
    proc = subprocess.run(
        [exe, "-hide_banner", "-loglevel", "error", "-i", path,
         "-map", "0:a:0", "-ac", "1", "-f", "f32le", "-c:a", "pcm_f32le", "pipe:1"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
        **POPEN_KWARGS,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace").strip() or "decode failed")
    return np.frombuffer(proc.stdout, dtype="<f4").copy()
