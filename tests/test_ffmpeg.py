from kvsrecorder.ffmpeg import (
    available_encoders,
    build_encode_command,
    command_to_string,
    parse_media_info,
)
from kvsrecorder.formats import (
    FORMATS,
    available_formats,
    capture_format_for,
    codec_by_id,
)

WAV_BANNER = """Input #0, wav, from 'rec.wav':
  Metadata:
    encoder         : Lavf61.7.100
  Duration: 00:00:05.12, bitrate: 768 kb/s
  Stream #0:0: Audio: pcm_s16le ([1][0][0][0] / 0x0001), 48000 Hz, mono, s16, 768 kb/s
"""

M4A_BANNER = """Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'rec.m4a':
  Duration: 00:01:02.50, start: 0.000000, bitrate: 131 kb/s
  Stream #0:0[0x1](und): Audio: aac (LC) (mp4a / 0x6134706D), 44100 Hz, mono, fltp, 128 kb/s (default)
"""

FLAC24_BANNER = """Input #0, flac, from 'rec.flac':
  Duration: 00:00:03.00, start: 0.000000, bitrate: 900 kb/s
  Stream #0:0: Audio: flac, 96000 Hz, mono, s32 (24 bit)
"""


FFMPEG9_MP3_BANNER = """Input #0, mp3, from 't.mp3':
  Metadata:
    encoder         : Lavf63.1.102
  Duration: 00:00:01.00, start: 0.023021, bitrate: 135 kb/s
  Stream #0:0: Audio: mp3 (mp3float), 48000 Hz, mono, fltp, 128 kb/s, start 0.023021
"""


def test_parse_ffmpeg9_extra_fields():
    info = parse_media_info(FFMPEG9_MP3_BANNER)
    assert info.codec == "mp3"
    assert info.sample_rate == 48000
    assert info.channels == 1
    assert info.sample_format == "fltp"
    assert info.bitrate == "128 kb/s"
    assert info.bit_depth == "n/a (lossy)"


def test_parse_wav():
    info = parse_media_info(WAV_BANNER)
    assert info.container == "wav"
    assert info.codec == "pcm_s16le"
    assert info.sample_rate == 48000
    assert info.channels == 1
    assert info.bit_depth == "16-bit"
    assert info.bitrate == "768 kb/s"
    assert abs(info.duration_s - 5.12) < 1e-9


def test_parse_m4a():
    info = parse_media_info(M4A_BANNER)
    assert info.container.startswith("mov,mp4,m4a")
    assert info.codec == "aac"
    assert info.sample_rate == 44100
    assert info.bit_depth == "n/a (lossy)"
    assert info.bitrate == "128 kb/s"


def test_parse_flac24():
    info = parse_media_info(FLAC24_BANNER)
    assert info.codec == "flac"
    assert info.bit_depth == "24-bit"


def test_capture_format_selection():
    s16, s24, f32 = (codec_by_id(i) for i in ("pcm_s16le", "pcm_s24le", "pcm_f32le"))
    assert capture_format_for([s16]) == "int16"
    assert capture_format_for([s16, s24]) == "int32"
    assert capture_format_for([s24, f32]) == "float32"


def test_build_command_no_overwrite_and_quiet():
    cmd = build_encode_command("ffmpeg", "/tmp/a b.mp3", codec_by_id("libmp3lame"), "256k",
                               48000, 1, "int16")
    assert "-n" in cmd and "-y" not in cmd
    assert "-nostats" in cmd
    assert cmd[cmd.index("-f") + 1] == "s16le"
    assert cmd[cmd.index("-b:a") + 1] == "256k"
    assert '"/tmp/a b.mp3"' in command_to_string(cmd)


def test_lossless_ignores_bitrate():
    cmd = build_encode_command("ffmpeg", "x.wav", codec_by_id("pcm_s24le"), "256k",
                               48000, 1, "int32")
    assert "-b:a" not in cmd
    assert cmd[cmd.index("-f") + 1] == "s32le"


def test_ids_are_unique():
    ids = [o.id for opts in FORMATS.values() for o in opts]
    assert len(ids) == len(set(ids))


def test_available_formats_filters(ffmpeg_exe):
    enc = set(available_encoders(ffmpeg_exe))
    assert "pcm_s16le" in enc
    filtered = available_formats({"pcm_s16le", "flac"})
    assert list(filtered) == ["wav", "flac"]
    assert [o.id for o in filtered["wav"]] == ["pcm_s16le"]
