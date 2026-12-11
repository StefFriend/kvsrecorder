from pathlib import Path

import numpy as np
import pytest

from kvsrecorder import forensic_log
from kvsrecorder.ffmpeg import decode_mono_float32, probe
from kvsrecorder.formats import codec_by_id
from kvsrecorder.recorder import AudioRecorder, OutputSpec, RecorderError
from kvsrecorder.utils import sha256_file

from conftest import wait_for_blocks


def _record(tmp_path, factory, ffmpeg_exe, specs, sr=48000, **kw):
    rec = AudioRecorder(ffmpeg_exe, stream_factory=factory, validate_device=False)
    paths = rec.start(tmp_path, specs, sr, **kw)
    wait_for_blocks(factory)
    return paths, rec.stop()


@pytest.mark.parametrize("fmt,codec_id,expected_codec,expected_depth", [
    ("wav", "pcm_s16le", "pcm_s16le", "16-bit"),
    ("wav", "pcm_s24le", "pcm_s24le", "24-bit"),
    ("wav", "pcm_f32le", "pcm_f32le", "32-bit float"),
    ("wav", "pcm_alaw", "pcm_alaw", "8-bit (G.711 A-law)"),
    ("flac", "flac24", "flac", "24-bit"),
    ("flac", "flac16", "flac", "16-bit"),
    ("mp3", "libmp3lame", "mp3", "n/a (lossy)"),
    ("m4a", "aac", "aac", "n/a (lossy)"),
])
def test_single_output(tmp_path, fake_stream_factory, ffmpeg_exe,
                       fmt, codec_id, expected_codec, expected_depth):
    sr = 8000 if codec_id == "pcm_alaw" else 48000
    spec = OutputSpec(fmt, codec_by_id(codec_id), "128k")
    paths, result = _record(tmp_path, fake_stream_factory, ffmpeg_exe, [spec], sr=sr)

    out = result.outputs[0]
    assert out.ok, out.messages
    assert Path(paths[0]).suffix == f".{fmt}"
    assert out.sha256 == sha256_file(paths[0])

    info = probe(paths[0], ffmpeg_exe)
    assert info.codec == expected_codec
    assert info.sample_rate == sr
    assert info.bit_depth == expected_depth

    # Log is complete and the hash in it is the final one
    log = Path(out.log_path)
    text = log.read_text(encoding="utf-8")
    assert "Status: COMPLETED" in text
    assert "In progress" not in text
    assert forensic_log.expected_hash_from_log(log) == out.sha256
    assert forensic_log.verify(paths[0]).matches is True


def test_24bit_wav_keeps_more_than_16_bits(tmp_path, fake_stream_factory, ffmpeg_exe):
    """A 24-bit file must contain real 24-bit samples, not padded 16-bit ones."""
    spec = OutputSpec("wav", codec_by_id("pcm_s24le"))
    paths, result = _record(tmp_path, fake_stream_factory, ffmpeg_exe, [spec])
    assert result.outputs[0].ok
    raw = Path(paths[0]).read_bytes()
    data_start = raw.index(b"data") + 8
    pcm = np.frombuffer(raw[data_start:data_start + 3 * 4800], dtype=np.uint8).reshape(-1, 3)
    # lowest byte must not always be zero
    assert np.count_nonzero(pcm[:, 0]) > 0


def test_dual_output_and_signal(tmp_path, fake_stream_factory, ffmpeg_exe):
    specs = [OutputSpec("wav", codec_by_id("pcm_s16le")),
             OutputSpec("mp3", codec_by_id("libmp3lame"), "192k")]
    paths, result = _record(tmp_path, fake_stream_factory, ffmpeg_exe, specs)
    assert [Path(p).name for p in paths] == [Path(paths[0]).stem + ".wav",
                                             Path(paths[0]).stem + "_2.mp3"]
    assert all(o.ok for o in result.outputs)
    assert result.duration_s == pytest.approx(1.5, abs=0.03)

    audio = decode_mono_float32(paths[0], ffmpeg_exe)
    assert audio.size == result.frames_captured
    assert np.max(np.abs(audio)) == pytest.approx(0.5, abs=0.01)


def test_never_overwrites(tmp_path, fake_stream_factory, ffmpeg_exe):
    spec = [OutputSpec("wav", codec_by_id("pcm_s16le"))]
    p1, _ = _record(tmp_path, fake_stream_factory, ffmpeg_exe, spec, base_name="same")
    h1 = sha256_file(p1[0])
    p2, _ = _record(tmp_path, fake_stream_factory, ffmpeg_exe, spec, base_name="same")
    assert p1[0] != p2[0]
    assert Path(p2[0]).name == "same_2.wav"
    assert sha256_file(p1[0]) == h1


def test_overflow_is_logged(tmp_path, fake_stream_factory, ffmpeg_exe):
    fake_stream_factory.options = {"overflow_at_block": 3}
    spec = [OutputSpec("wav", codec_by_id("pcm_s16le"))]
    _, result = _record(tmp_path, fake_stream_factory, ffmpeg_exe, spec)
    assert result.input_overflows == 1
    text = Path(result.outputs[0].log_path).read_text(encoding="utf-8")
    assert "Input Overflows (lost buffers): 1" in text
    assert "WARNING: 1 input overflow" in text


def test_long_recording_does_not_stall(tmp_path, fake_stream_factory, ffmpeg_exe):
    """5 minutes of audio pushed as fast as possible through two encoders."""
    fake_stream_factory.options = {"seconds": 300}
    specs = [OutputSpec("wav", codec_by_id("pcm_s16le")),
             OutputSpec("ogg", codec_by_id("libvorbis"), "128k")]
    _, result = _record(tmp_path, fake_stream_factory, ffmpeg_exe, specs, sr=16000)
    assert all(o.ok for o in result.outputs)
    assert result.duration_s == pytest.approx(300, abs=0.1)


def test_tampering_is_detected(tmp_path, fake_stream_factory, ffmpeg_exe):
    spec = [OutputSpec("wav", codec_by_id("pcm_s16le"))]
    paths, _ = _record(tmp_path, fake_stream_factory, ffmpeg_exe, spec)
    with open(paths[0], "r+b") as f:
        f.seek(-10, 2)
        f.write(b"\x00" * 10)
    assert forensic_log.verify(paths[0]).matches is False


def test_start_twice_rejected(tmp_path, fake_stream_factory, ffmpeg_exe):
    fake_stream_factory.options = {"seconds": 0.5}
    rec = AudioRecorder(ffmpeg_exe, stream_factory=fake_stream_factory, validate_device=False)
    spec = [OutputSpec("wav", codec_by_id("pcm_s16le"))]
    rec.start(tmp_path, spec, 48000)
    with pytest.raises(RecorderError):
        rec.start(tmp_path, spec, 48000)
    wait_for_blocks(fake_stream_factory)
    rec.stop()


@pytest.mark.parametrize("sr", [8000, 16000, 22050, 44100, 48000, 96000])
def test_every_codec_bitrate_combination(tmp_path, ffmpeg_exe, sr):
    """Every option offered by the UI must produce a valid file."""
    import subprocess

    from kvsrecorder.ffmpeg import build_encode_command
    from kvsrecorder.formats import BITRATES, FORMATS

    x = (0.3 * np.sin(2 * np.pi * 300 * np.arange(sr // 4) / sr) * 32767).astype("<i2")
    for fmt, options in FORMATS.items():
        for opt in options:
            for br in (BITRATES if opt.uses_bitrate else [None]):
                out = tmp_path / f"{opt.id}_{br}.{fmt}"
                cap = opt.capture
                data = {"int16": x, "int32": x.astype("<i4") << 16,
                        "float32": (x / 32768).astype("<f4")}[cap]
                cmd = build_encode_command(ffmpeg_exe, str(out), opt, br, sr, 1, cap)
                proc = subprocess.run(cmd, input=data.tobytes(), capture_output=True)
                assert proc.returncode == 0, (fmt, opt.id, br, proc.stderr.decode())
                assert out.stat().st_size > 0
