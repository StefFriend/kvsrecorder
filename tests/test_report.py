import subprocess

import numpy as np
import pytest

from kvsrecorder.report import analyse, generate_report, spectrogram_db
from kvsrecorder.utils import format_duration, format_timestamp, now_local


def _make_wav(path, ffmpeg_exe, seconds=2, sr=16000, extra=()):
    subprocess.run(
        [ffmpeg_exe, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", f"sine=frequency=440:sample_rate={sr}:duration={seconds}",
         *extra, str(path)], check=True)


def test_analyse_sine():
    sr = 16000
    t = np.arange(sr) / sr
    x = (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    s = analyse(x)
    assert s.peak_dbfs == pytest.approx(-6.02, abs=0.05)
    assert s.rms_dbfs == pytest.approx(-9.03, abs=0.05)
    assert s.crest_factor_db == pytest.approx(3.01, abs=0.05)
    assert s.clipped_samples == 0


def test_spectrogram_bounded_columns():
    x = np.random.default_rng(0).standard_normal(48000 * 600).astype(np.float32) * 0.1
    s_db, n_fft = spectrogram_db(x, 48000)
    assert n_fft == 2048
    assert s_db.shape[0] == 1025
    assert s_db.shape[1] <= 3001
    assert s_db.max() == pytest.approx(0.0)


def test_generate_report_pdf(tmp_path, ffmpeg_exe):
    wav = tmp_path / "sàmple voce.wav"   # non-ASCII name must not break the PDF
    _make_wav(wav, ffmpeg_exe)
    pdf = generate_report(wav)
    assert pdf.exists() and pdf.stat().st_size > 20_000
    assert pdf.read_bytes().startswith(b"%PDF")
    # a second report never overwrites the first
    pdf2 = generate_report(wav)
    assert pdf2 != pdf


def test_report_lossy(tmp_path, ffmpeg_exe):
    m4a = tmp_path / "x.m4a"
    _make_wav(m4a, ffmpeg_exe, extra=("-c:a", "aac", "-b:a", "64k"))
    assert generate_report(m4a).exists()


def test_report_rejects_empty(tmp_path):
    p = tmp_path / "empty.wav"
    p.write_bytes(b"")
    with pytest.raises(ValueError):
        generate_report(p)


def test_formatting():
    assert format_duration(3723.4567) == "01:02:03.457"
    assert format_duration(59.9996) == "00:01:00.000"
    ts = format_timestamp(now_local())
    assert ts[-5] in "+-"
