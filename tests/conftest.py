import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kvsrecorder.ffmpeg import find_ffmpeg  # noqa: E402


class _Status:
    def __init__(self, overflow=False):
        self.input_overflow = overflow

    def __bool__(self):
        return self.input_overflow


class FakeStream:
    """Stands in for sounddevice.RawInputStream: feeds a 1 kHz sine."""

    def __init__(self, samplerate, blocksize, device, channels, dtype, callback,
                 seconds=1.5, overflow_at_block=None):
        self.sr, self.bs, self.ch, self.dtype = samplerate, blocksize, channels, dtype
        self.cb = callback
        self.total_blocks = int(np.ceil(seconds * samplerate / blocksize))
        self.overflow_at = overflow_at_block
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self.blocks_sent = 0

    def _run(self):
        t0 = 0
        for i in range(self.total_blocks):
            if self._stop.is_set():
                break
            n = np.arange(t0, t0 + self.bs)
            x = 0.5 * np.sin(2 * np.pi * 1000 * n / self.sr)
            if self.dtype == "int16":
                data = (x * 32767).astype("<i2")
            elif self.dtype == "int32":
                data = (x * 2147483647).astype("<i4")
            else:
                data = x.astype("<f4")
            data = np.repeat(data[:, None], self.ch, axis=1)
            self.cb(memoryview(data.tobytes()), self.bs, None,
                    _Status(self.overflow_at == i))
            t0 += self.bs
            self.blocks_sent += 1
        self._done = True

    def start(self):
        self._thread.start()

    def stop(self):
        self._thread.join(timeout=30)
        self._stop.set()

    def close(self):
        self._stop.set()


@pytest.fixture(scope="session")
def ffmpeg_exe():
    try:
        return find_ffmpeg()
    except Exception:
        pytest.skip("FFmpeg not available")


@pytest.fixture
def fake_stream_factory():
    created = []

    def factory(**kwargs):
        s = FakeStream(**kwargs, **factory.options)
        created.append(s)
        return s

    factory.options = {}
    factory.created = created
    return factory


def wait_for_blocks(factory, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if factory.created and not factory.created[-1]._thread.is_alive():
            return
        time.sleep(0.05)
