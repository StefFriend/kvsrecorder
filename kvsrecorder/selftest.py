"""Headless self-test, used by CI on the packaged app.

``KVSrecorder --self-test result.json`` checks, inside the frozen bundle,
that FFmpeg is the bundled one and has the required encoders, that
PortAudio loads, and that a full record -> log -> report cycle works
(using a synthetic input instead of a microphone). Exit code 0 = pass.
"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import traceback
from pathlib import Path

import numpy as np

REQUIRED_ENCODERS = {"pcm_s16le", "pcm_s24le", "pcm_f32le", "pcm_alaw", "pcm_mulaw",
                     "flac", "libmp3lame", "libvorbis", "libopus", "aac"}


class _SyntheticStream:
    def __init__(self, samplerate, blocksize, device, channels, dtype, callback):
        self.sr, self.bs, self.dtype, self.cb = samplerate, blocksize, dtype, callback
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        for i in range(int(self.sr / self.bs)):  # ~1 s
            n = np.arange(i * self.bs, (i + 1) * self.bs)
            x = 0.25 * np.sin(2 * np.pi * 440 * n / self.sr)
            if self.dtype == "int16":
                data = (x * 32767).astype("<i2")
            elif self.dtype == "int32":
                data = (x * 2147483647).astype("<i4")
            else:
                data = x.astype("<f4")
            self.cb(memoryview(data.tobytes()), self.bs, None, None)

    def start(self):
        self.thread.start()

    def stop(self):
        self.thread.join(timeout=30)

    def close(self):
        pass


def run(output: str | None) -> int:
    from kvsrecorder import APP_VERSION
    from kvsrecorder.ffmpeg import available_encoders, ffmpeg_version, find_ffmpeg
    from kvsrecorder.formats import codec_by_id
    from kvsrecorder.paths import bundle_dir, is_frozen
    from kvsrecorder.recorder import AudioRecorder, OutputSpec
    from kvsrecorder.report import generate_report

    result: dict = {"version": APP_VERSION, "frozen": is_frozen(), "checks": {}}
    ok = True

    def check(name, fn):
        nonlocal ok
        try:
            value = fn()
            result["checks"][name] = {"ok": True, "value": value}
        except Exception as exc:
            ok = False
            result["checks"][name] = {"ok": False, "error": f"{exc}",
                                      "trace": traceback.format_exc()}

    def ffmpeg_check():
        exe = find_ffmpeg()
        if is_frozen() and not Path(exe).resolve().is_relative_to(bundle_dir().resolve()):
            raise RuntimeError(f"FFmpeg is not the bundled one: {exe}")
        missing = REQUIRED_ENCODERS - set(available_encoders(exe))
        if missing:
            raise RuntimeError(f"missing encoders: {sorted(missing)}")
        return {"path": exe, "version": ffmpeg_version(exe)}

    def portaudio_check():
        import sounddevice as sd

        return sd.get_portaudio_version()[1]

    def pipeline_check():
        with tempfile.TemporaryDirectory() as tmp:
            rec = AudioRecorder(stream_factory=_SyntheticStream, validate_device=False)
            rec.start(tmp, [OutputSpec("wav", codec_by_id("pcm_s24le")),
                            OutputSpec("mp3", codec_by_id("libmp3lame"), "192k")], 48000)
            res = rec.stop()
            bad = [o.path for o in res.outputs if not o.ok]
            if bad:
                raise RuntimeError(f"encoding failed: {bad} {[o.messages for o in res.outputs]}")
            pdf = generate_report(res.outputs[0].path)
            return {"frames": res.frames_captured, "sha256": res.outputs[0].sha256,
                    "report_bytes": pdf.stat().st_size}

    check("ffmpeg", ffmpeg_check)
    check("portaudio", portaudio_check)
    check("pipeline", pipeline_check)
    result["ok"] = ok

    text = json.dumps(result, indent=2)
    if output:
        Path(output).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(run(sys.argv[1] if len(sys.argv) > 1 else None))
