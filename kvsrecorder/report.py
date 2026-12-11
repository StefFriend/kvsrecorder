"""PDF report generation (no GUI code).

The technical metadata in the report is read from the file itself (via
FFmpeg), not from the current GUI settings: a report must describe the
file being analysed, which may have been recorded with different settings
or by another tool.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import matplotlib

matplotlib.use("Agg")  # thread-safe, no GUI backend
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from fpdf import FPDF  # noqa: E402
from fpdf.enums import XPos, YPos  # noqa: E402

from kvsrecorder import APP_NAME, APP_VERSION, forensic_log  # noqa: E402
from kvsrecorder.ffmpeg import (  # noqa: E402
    MediaInfo,
    decode_mono_float32,
    ffmpeg_version,
    find_ffmpeg,
    probe,
)
from kvsrecorder.utils import (  # noqa: E402
    format_duration,
    format_timestamp,
    human_size,
    now_local,
    sha256_file,
)

BLUE = (26, 115, 232)
BLUE_HEX = "#1a73e8"
WAVE_HEX = "#4CAF50"
MAX_PLOT_COLUMNS = 3000
EPS = 1e-12

Progress = Callable[[str], None]


# --------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------

@dataclass
class AudioStats:
    n_samples: int
    peak: float
    peak_dbfs: float
    rms_dbfs: float
    crest_factor_db: float
    dc_offset: float
    clipped_samples: int


def _db(x: float) -> float:
    return float(20 * np.log10(max(x, EPS)))


def analyse(audio: np.ndarray) -> AudioStats:
    if audio.size == 0:
        return AudioStats(0, 0.0, -np.inf, -np.inf, 0.0, 0.0, 0)
    a = audio.astype(np.float64)
    peak = float(np.max(np.abs(a)))
    rms = float(np.sqrt(np.mean(a * a)))
    return AudioStats(
        n_samples=int(a.size),
        peak=peak,
        peak_dbfs=_db(peak),
        rms_dbfs=_db(rms),
        crest_factor_db=_db(peak) - _db(rms) if rms > 0 else 0.0,
        dc_offset=float(np.mean(a)),
        clipped_samples=int(np.count_nonzero(np.abs(a) >= 0.999)),
    )


def spectrogram_db(audio: np.ndarray, sr: int, max_cols: int = MAX_PLOT_COLUMNS,
                   top_db: float = 80.0) -> tuple[np.ndarray, float]:
    """Magnitude spectrogram in dB (re max), hop adapted to the file length
    so memory use stays bounded on long recordings. Returns (S_db, n_fft)."""
    n_fft = 2048 if sr >= 32000 else 1024 if sr >= 16000 else 512
    x = audio.astype(np.float32)
    if x.size < n_fft:
        x = np.pad(x, (0, n_fft - x.size))
    hop = max(n_fft // 4, int(np.ceil((x.size - n_fft) / max_cols)) or 1)
    frames = np.lib.stride_tricks.sliding_window_view(x, n_fft)[::hop]
    window = np.hanning(n_fft).astype(np.float32)
    mag = np.empty((n_fft // 2 + 1, frames.shape[0]), dtype=np.float32)
    for i in range(0, frames.shape[0], 256):
        chunk = frames[i:i + 256] * window
        mag[:, i:i + 256] = np.abs(np.fft.rfft(chunk, axis=1)).T
    s_db = 20 * np.log10(np.maximum(mag, EPS))
    s_db -= s_db.max()
    return np.maximum(s_db, -top_db), n_fft


def _envelope(audio: np.ndarray, cols: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = audio.size
    if n <= cols * 2:
        idx = np.arange(n)
        return idx, audio, audio
    bucket = int(np.ceil(n / cols))
    pad = (-n) % bucket
    a = np.pad(audio, (0, pad), mode="edge").reshape(-1, bucket)
    idx = np.arange(a.shape[0]) * bucket + bucket / 2
    return idx, a.min(axis=1), a.max(axis=1)


def render_figure(audio: np.ndarray, sr: int) -> bytes:
    duration = audio.size / sr if sr else 0.0
    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(10, 7), dpi=150, gridspec_kw={"hspace": 0.45}
    )
    try:
        idx, lo, hi = _envelope(audio, MAX_PLOT_COLUMNS)
        t = idx / sr
        if lo is hi:
            ax1.plot(t, lo, color=WAVE_HEX, linewidth=0.6)
        else:
            ax1.fill_between(t, lo, hi, color=WAVE_HEX, linewidth=0)
        ax1.set_xlim(0, duration)
        ax1.set_ylim(-1.0, 1.0)
        ax1.set_title("Waveform", color=BLUE_HEX, fontweight="bold")
        ax1.set_xlabel("Time (s)", color=BLUE_HEX)
        ax1.set_ylabel("Amplitude (FS)", color=BLUE_HEX)
        ax1.grid(True, color="#e8f0fe", linewidth=0.5)

        s_db, n_fft = spectrogram_db(audio, sr)
        img = ax2.imshow(
            s_db, origin="lower", aspect="auto", cmap="Greens",
            extent=[0, duration, 0, sr / 2], interpolation="nearest",
        )
        ax2.set_title(f"Spectrogram (Hann, N={n_fft})", color=BLUE_HEX, fontweight="bold")
        ax2.set_xlabel("Time (s)", color=BLUE_HEX)
        ax2.set_ylabel("Frequency (Hz)", color=BLUE_HEX)
        cbar = fig.colorbar(img, ax=ax2, format="%+2.0f dB", pad=0.02)
        cbar.set_label("Magnitude (dB re max)", color=BLUE_HEX)
        # keep the time axes of waveform and spectrogram aligned
        fig.canvas.draw()
        p1, p2 = ax1.get_position(), ax2.get_position()
        ax1.set_position([p2.x0, p1.y0, p2.width, p1.height])

        buf = io.BytesIO()
        fig.savefig(buf, format="png", bbox_inches="tight", facecolor="white")
        return buf.getvalue()
    finally:
        plt.close(fig)


# --------------------------------------------------------------------------
# PDF
# --------------------------------------------------------------------------

def _font_dir() -> Path:
    return Path(matplotlib.get_data_path()) / "fonts" / "ttf"


class _ReportPDF(FPDF):
    def __init__(self):
        super().__init__(format="A4")
        self.set_auto_page_break(True, margin=18)
        self.set_margins(15, 15, 15)
        fonts = _font_dir()
        try:
            self.add_font("DejaVu", "", str(fonts / "DejaVuSans.ttf"))
            self.add_font("DejaVu", "B", str(fonts / "DejaVuSans-Bold.ttf"))
            self.add_font("DejaVu", "I", str(fonts / "DejaVuSans-Oblique.ttf"))
            self.add_font("DejaVuMono", "", str(fonts / "DejaVuSansMono.ttf"))
            self.f_text, self.f_mono = "DejaVu", "DejaVuMono"
        except Exception:  # pragma: no cover - fonts always ship with matplotlib
            self.f_text, self.f_mono = "Helvetica", "Courier"

    def header(self):
        self.set_font(self.f_text, "B", 16)
        self.set_text_color(*BLUE)
        self.cell(0, 9, f"{APP_NAME} v{APP_VERSION}", align="C",
                  new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(3)

    def footer(self):
        self.set_y(-13)
        self.set_font(self.f_text, "I", 8)
        self.set_text_color(*BLUE)
        self.cell(0, 8, f"Page {self.page_no()}/{{nb}}", align="C")

    def section(self, title: str):
        self.ln(3)
        self.set_font(self.f_text, "B", 12)
        self.set_text_color(*BLUE)
        self.cell(0, 8, title, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_draw_color(*BLUE)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.ln(2)
        self.set_text_color(0, 0, 0)

    def row(self, label: str, value: str, mono: bool = False):
        self.set_font(self.f_text, "B", 9.5)
        self.cell(52, 6, label, new_x=XPos.RIGHT, new_y=YPos.TOP)
        self.set_font(self.f_mono if mono else self.f_text, "", 8.5 if mono else 9.5)
        self.multi_cell(0, 6, value, new_x=XPos.LMARGIN, new_y=YPos.NEXT)


def default_report_path(audio_path: str | Path) -> Path:
    p = Path(audio_path)
    candidate = p.with_name(f"{p.stem}_report.pdf")
    n = 2
    while candidate.exists():
        candidate = p.with_name(f"{p.stem}_report_{n}.pdf")
        n += 1
    return candidate


def generate_report(audio_path: str | Path, pdf_path: str | Path | None = None,
                    progress: Progress | None = None) -> Path:
    say = progress or (lambda _msg: None)
    audio_path = Path(audio_path)
    if not audio_path.is_file() or audio_path.stat().st_size == 0:
        raise ValueError(f"Invalid or empty file: {audio_path}")
    pdf_path = Path(pdf_path) if pdf_path else default_report_path(audio_path)
    exe = find_ffmpeg()

    say("Calculating SHA-256...")
    file_hash = sha256_file(audio_path)
    size = audio_path.stat().st_size
    log = forensic_log.find_log(audio_path)
    expected = forensic_log.expected_hash_from_log(log) if log else None

    say("Reading stream metadata...")
    info: MediaInfo = probe(str(audio_path), exe)

    say("Decoding audio...")
    audio = decode_mono_float32(str(audio_path), exe)
    sr = info.sample_rate
    if not sr:
        raise ValueError("Unable to determine the sample rate of the file.")

    say("Computing statistics...")
    stats = analyse(audio)

    say("Rendering waveform and spectrogram...")
    figure_png = render_figure(audio, sr)

    say("Writing PDF...")
    pdf = _ReportPDF()
    pdf.add_page()
    pdf.set_font(pdf.f_text, "B", 14)
    pdf.set_text_color(*BLUE)
    pdf.cell(0, 9, "Audio File Report", align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    pdf.section("File Information")
    pdf.row("File name:", audio_path.name)
    pdf.row("Location:", str(audio_path.parent))
    pdf.row("File size:", f"{size} bytes ({human_size(size)})")
    pdf.row("SHA-256:", file_hash, mono=True)
    if log:
        status = "MATCH" if expected and expected.lower() == file_hash else (
            "MISMATCH" if expected else "no hash in log")
        pdf.row("Recording log:", log.name)
        pdf.row("Hash in log:", expected or "n/a", mono=True)
        pdf.row("Integrity check:", status)
    else:
        pdf.row("Recording log:", "not found")
    pdf.row("Report date:", format_timestamp(now_local()))

    pdf.section("Technical Specifications (read from file)")
    pdf.row("Container:", info.container)
    pdf.row("Codec:", info.codec_detail or info.codec)
    pdf.row("Bit depth:", info.bit_depth)
    pdf.row("Sample rate:", f"{info.sample_rate} Hz")
    layout = info.channel_layout
    pdf.row("Channels:", f"{info.channels}" + ("" if "channel" in layout else f" ({layout})"))
    pdf.row("Bitrate:", info.bitrate)
    pdf.row("Duration:", format_duration(stats.n_samples / sr))
    pdf.row("Samples (decoded):", str(stats.n_samples))
    if info.stream_line:
        pdf.row("Stream:", info.stream_line, mono=True)

    pdf.section("Signal Analysis (mono, full scale = 1.0)")
    pdf.row("Peak level:", f"{stats.peak:.6f}  ({stats.peak_dbfs:.2f} dBFS)")
    pdf.row("RMS level:", f"{stats.rms_dbfs:.2f} dBFS")
    pdf.row("Crest factor:", f"{stats.crest_factor_db:.2f} dB")
    pdf.row("DC offset:", f"{stats.dc_offset:+.6f}")
    pdf.row("Clipped samples:", f"{stats.clipped_samples} (|x| ≥ 0.999)")

    pdf.section("Tools")
    pdf.row("Software:", f"{APP_NAME} v{APP_VERSION}")
    pdf.row("FFmpeg:", ffmpeg_version(exe))

    pdf.add_page()
    pdf.image(io.BytesIO(figure_png), x=pdf.l_margin, w=pdf.w - pdf.l_margin - pdf.r_margin)

    pdf.output(str(pdf_path))
    return pdf_path
