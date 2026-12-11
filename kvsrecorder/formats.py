"""Supported output formats and codecs.

Each codec option declares:

* the FFmpeg encoder it needs,
* the nominal bit depth written to the file,
* the capture sample format required to preserve that bit depth
  (a 24-bit WAV must be fed with more than 16 bits per sample),
* the extra FFmpeg output options.

Keeping this in one table avoids the duplicated if/elif chains that used to
live in both the UI and the recorder.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Capture sample formats, ordered by precision.
CAPTURE_INT16 = "int16"
CAPTURE_INT32 = "int32"
CAPTURE_FLOAT32 = "float32"

_CAPTURE_RANK = {CAPTURE_INT16: 0, CAPTURE_INT32: 1, CAPTURE_FLOAT32: 2}

# sounddevice dtype -> FFmpeg raw input format
FFMPEG_RAW_INPUT = {
    CAPTURE_INT16: "s16le",
    CAPTURE_INT32: "s32le",
    CAPTURE_FLOAT32: "f32le",
}

SAMPLE_RATES = [8000, 16000, 22050, 44100, 48000, 96000]
DEFAULT_SAMPLE_RATE = 48000
BITRATES = ["64k", "96k", "128k", "192k", "256k", "320k"]
DEFAULT_BITRATE = "256k"


@dataclass(frozen=True)
class CodecOption:
    id: str                      # stable identifier stored in settings
    label: str                   # text shown in the UI
    encoder: str                 # FFmpeg encoder name (ffmpeg -encoders)
    bit_depth: str               # human readable nominal bit depth
    capture: str = CAPTURE_INT16
    uses_bitrate: bool = False
    lossy: bool = False
    extra_args: tuple[str, ...] = field(default_factory=tuple)
    max_bitrate: str | None = None      # encoder limit for a mono stream
    rate_control: str = ""              # described in the log when no bitrate is used

    def effective_bitrate(self, bitrate: str | None) -> str | None:
        """Bitrate actually passed to FFmpeg (clamped to the encoder limit)."""
        if not self.uses_bitrate or not bitrate:
            return None
        if self.max_bitrate and _kbps(bitrate) > _kbps(self.max_bitrate):
            return self.max_bitrate
        return bitrate

    def output_args(self, bitrate: str | None) -> list[str]:
        args = ["-c:a", self.encoder, *self.extra_args]
        eff = self.effective_bitrate(bitrate)
        if eff:
            args += ["-b:a", eff]
        return args


def _kbps(bitrate: str) -> int:
    return int(bitrate.lower().rstrip("k"))


FORMATS: dict[str, list[CodecOption]] = {
    "wav": [
        CodecOption("pcm_s16le", "PCM 16-bit", "pcm_s16le", "16-bit"),
        CodecOption("pcm_s24le", "PCM 24-bit", "pcm_s24le", "24-bit", capture=CAPTURE_INT32),
        CodecOption("pcm_f32le", "PCM 32-bit float", "pcm_f32le", "32-bit float",
                    capture=CAPTURE_FLOAT32),
        CodecOption("pcm_alaw", "G.711 A-law (8-bit)", "pcm_alaw", "8-bit (G.711 A-law)"),
        CodecOption("pcm_mulaw", "G.711 µ-law (8-bit)", "pcm_mulaw", "8-bit (G.711 µ-law)"),
    ],
    "flac": [
        CodecOption("flac16", "FLAC 16-bit", "flac", "16-bit",
                    extra_args=("-sample_fmt", "s16", "-compression_level", "8")),
        CodecOption("flac24", "FLAC 24-bit", "flac", "24-bit", capture=CAPTURE_INT32,
                    extra_args=("-sample_fmt", "s32", "-compression_level", "8")),
    ],
    "mp3": [
        CodecOption("libmp3lame", "MP3 (LAME)", "libmp3lame", "n/a (lossy)",
                    uses_bitrate=True, lossy=True),
    ],
    "ogg": [
        # libvorbis rejects many bitrate/sample-rate pairs (e.g. 128k at 16 kHz):
        # quality-based VBR works at every sample rate.
        CodecOption("libvorbis", "Vorbis (VBR, quality 4)", "libvorbis", "n/a (lossy)",
                    lossy=True, extra_args=("-q:a", "4"), rate_control="VBR quality 4"),
        CodecOption("libopus", "Opus", "libopus", "n/a (lossy)",
                    uses_bitrate=True, lossy=True, max_bitrate="256k"),
    ],
    "m4a": [
        CodecOption("aac", "AAC-LC", "aac", "n/a (lossy)", uses_bitrate=True, lossy=True),
    ],
}


def codec_by_id(codec_id: str) -> CodecOption | None:
    for options in FORMATS.values():
        for opt in options:
            if opt.id == codec_id:
                return opt
    return None


def available_formats(encoders: set[str] | None) -> dict[str, list[CodecOption]]:
    """Return the format table filtered by the encoders FFmpeg actually has.

    ``encoders=None`` means "unknown" and returns the full table.
    """
    if encoders is None:
        return {fmt: list(opts) for fmt, opts in FORMATS.items()}
    result: dict[str, list[CodecOption]] = {}
    for fmt, opts in FORMATS.items():
        usable = [o for o in opts if o.encoder in encoders]
        if usable:
            result[fmt] = usable
    return result


def capture_format_for(codecs: list[CodecOption]) -> str:
    """Pick the capture sample format that satisfies every requested output."""
    best = CAPTURE_INT16
    for c in codecs:
        if _CAPTURE_RANK[c.capture] > _CAPTURE_RANK[best]:
            best = c.capture
    return best
