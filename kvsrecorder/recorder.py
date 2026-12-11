"""Audio capture and encoding engine (no GUI code).

Design
------
* PortAudio (via ``sounddevice``) delivers blocks to a real-time callback.
  The callback only copies the block into per-output queues: it never
  blocks on I/O. (Writing to FFmpeg's stdin from the callback, as earlier
  versions did, makes the capture stall whenever FFmpeg is slow.)
* One writer thread per output feeds FFmpeg's stdin.
* One drain thread per output reads FFmpeg's stderr, so the pipe can never
  fill up and freeze FFmpeg during long recordings.
* Input overflows reported by PortAudio are counted and written to the log:
  they mean audio was lost and must be disclosed.
"""

from __future__ import annotations

import collections
import queue
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from kvsrecorder import forensic_log
from kvsrecorder.ffmpeg import (
    POPEN_KWARGS,
    build_encode_command,
    command_to_string,
    ffmpeg_version,
    find_ffmpeg,
)
from kvsrecorder.formats import CodecOption, capture_format_for
from kvsrecorder.paths import unique_stem
from kvsrecorder.utils import now_local

BLOCK_SIZE = 1024
LEVEL_HISTORY_SECONDS = 2.0
_SCALE = {"int16": 32768.0, "int32": 2147483648.0, "float32": 1.0}


class RecorderError(RuntimeError):
    pass


@dataclass(frozen=True)
class InputDevice:
    index: int
    name: str
    host_api: str
    max_input_channels: int
    default_samplerate: float
    is_default: bool = False

    @property
    def label(self) -> str:
        return f"{self.name} — {self.host_api}"


@dataclass
class OutputSpec:
    fmt: str
    codec: CodecOption
    bitrate: str | None = None


@dataclass
class OutputResult:
    path: str
    log_path: str
    ok: bool
    sha256: str | None
    size_bytes: int | None
    returncode: int | None
    messages: list[str]


@dataclass
class RecordingResult:
    outputs: list[OutputResult]
    frames_captured: int
    input_overflows: int
    samplerate: int

    @property
    def primary_ok(self) -> bool:
        return bool(self.outputs) and self.outputs[0].ok

    @property
    def duration_s(self) -> float:
        return self.frames_captured / self.samplerate if self.samplerate else 0.0


@dataclass
class _Output:
    spec: OutputSpec
    path: str
    log_path: str
    command: list[str]
    log: forensic_log.LogData
    process: subprocess.Popen | None = None
    queue: "queue.Queue[bytes | None]" = field(default_factory=queue.Queue)
    writer: threading.Thread | None = None
    drain: threading.Thread | None = None
    messages: list[str] = field(default_factory=list)
    write_error: str | None = None


def _default_stream_factory(**kwargs):
    import sounddevice as sd

    return sd.RawInputStream(**kwargs)


def list_input_devices() -> list[InputDevice]:
    import sounddevice as sd

    try:
        default_in = sd.default.device[0]
    except Exception:
        default_in = -1
    hostapis = sd.query_hostapis()
    devices = []
    for idx, dev in enumerate(sd.query_devices()):
        if dev["max_input_channels"] > 0:
            devices.append(InputDevice(
                index=idx,
                name=dev["name"],
                host_api=hostapis[dev["hostapi"]]["name"],
                max_input_channels=dev["max_input_channels"],
                default_samplerate=dev["default_samplerate"],
                is_default=(idx == default_in),
            ))
    return devices


def check_input_settings(device: int | None, samplerate: int, channels: int, dtype: str) -> None:
    """Raise RecorderError with a readable message if the device can't do it."""
    import sounddevice as sd

    try:
        sd.check_input_settings(device=device, samplerate=samplerate,
                                channels=channels, dtype=dtype)
    except Exception as exc:
        raise RecorderError(
            f"The selected input device does not support {samplerate} Hz, "
            f"{channels} channel(s), {dtype} capture.\n\nDetails: {exc}"
        ) from exc


class AudioRecorder:
    """Records one input stream into one or more FFmpeg-encoded files."""

    def __init__(
        self,
        ffmpeg_exe: str | None = None,
        stream_factory: Callable[..., object] | None = None,
        validate_device: bool = True,
    ):
        self.ffmpeg_exe = ffmpeg_exe or find_ffmpeg()
        self._stream_factory = stream_factory or _default_stream_factory
        self._validate_device = validate_device
        self._stream = None
        self._outputs: list[_Output] = []
        self._lock = threading.Lock()
        self._levels: collections.deque[np.ndarray] = collections.deque()
        self._levels_max = 1
        self.samplerate = 0
        self.channels = 1
        self.capture_format = "int16"
        self.frames_captured = 0
        self.input_overflows = 0
        self.started_monotonic = 0.0

    # ------------------------------------------------------------------ state
    @property
    def is_recording(self) -> bool:
        return self._stream is not None

    @property
    def output_paths(self) -> list[str]:
        return [o.path for o in self._outputs]

    def failed_outputs(self) -> list[str]:
        """Outputs whose FFmpeg process already exited during the recording."""
        return [o.path for o in self._outputs
                if o.process is not None and o.process.poll() is not None]

    def elapsed(self) -> float:
        return time.monotonic() - self.started_monotonic if self.is_recording else 0.0

    def recent_audio(self) -> np.ndarray:
        """Last ~2 s of captured audio, mono, normalised to [-1, 1]."""
        with self._lock:
            blocks = list(self._levels)
        if not blocks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(blocks)

    # ------------------------------------------------------------------ start
    def start(
        self,
        output_dir: str | Path,
        outputs: list[OutputSpec],
        samplerate: int,
        device: InputDevice | None = None,
        channels: int = 1,
        base_name: str | None = None,
    ) -> list[str]:
        if self.is_recording:
            raise RecorderError("A recording is already in progress.")
        if not outputs:
            raise RecorderError("No output format selected.")

        output_dir = Path(output_dir)
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise RecorderError(f"Cannot create the output folder:\n{output_dir}\n\n{exc}") from exc

        self.samplerate = int(samplerate)
        self.channels = int(channels)
        self.capture_format = capture_format_for([o.codec for o in outputs])
        device_index = device.index if device else None

        if self._validate_device:
            check_input_settings(device_index, self.samplerate, self.channels, self.capture_format)

        start_time = now_local()
        stem = base_name or f"rec_{start_time.strftime('%Y%m%d-%H%M%S')}"
        # The primary file is <stem>.<fmt>; additional outputs are <stem>_2, _3...
        all_files = [f".{o.fmt}" for o in outputs] + [forensic_log.LOG_SUFFIX]
        stem = unique_stem(output_dir, stem, all_files)
        names = [stem] + [f"{stem}_{i + 1}" for i in range(1, len(outputs))]

        version = ffmpeg_version(self.ffmpeg_exe)
        self._outputs = []
        for spec, name in zip(outputs, names):
            path = str(output_dir / f"{name}.{spec.fmt}")
            log_path = str(forensic_log.log_path_for(path))
            cmd = build_encode_command(self.ffmpeg_exe, path, spec.codec, spec.bitrate,
                                       self.samplerate, self.channels, self.capture_format)
            log = forensic_log.LogData(
                audio_path=path, start=start_time,
                device_name=device.name if device else "System default input",
                host_api=device.host_api if device else "default",
                device_index=device_index,
                samplerate=self.samplerate, channels=self.channels,
                capture_format=self.capture_format,
                container=spec.fmt, codec_label=spec.codec.label, encoder=spec.codec.encoder,
                bit_depth=spec.codec.bit_depth,
                bitrate=(spec.codec.effective_bitrate(spec.bitrate)
                         or spec.codec.rate_control or "n/a"),
                ffmpeg_path=self.ffmpeg_exe, ffmpeg_version=version,
                ffmpeg_command=command_to_string(cmd),
            )
            self._outputs.append(_Output(spec=spec, path=path, log_path=log_path,
                                         command=cmd, log=log))

        self.frames_captured = 0
        self.input_overflows = 0
        self._levels.clear()
        self._levels_max = max(1, int(LEVEL_HISTORY_SECONDS * self.samplerate / BLOCK_SIZE))

        try:
            for out in self._outputs:
                self._spawn(out)
            self._stream = self._stream_factory(
                samplerate=self.samplerate,
                blocksize=BLOCK_SIZE,
                device=device_index,
                channels=self.channels,
                dtype=self.capture_format,
                callback=self._callback,
            )
            start_time = now_local()
            for out in self._outputs:
                out.log.start = start_time
                forensic_log.write(out.log_path, out.log)
            self.started_monotonic = time.monotonic()
            self._stream.start()
        except Exception as exc:
            self._abort()
            if isinstance(exc, RecorderError):
                raise
            raise RecorderError(f"Unable to start the recording:\n{exc}") from exc
        return self.output_paths

    def _spawn(self, out: _Output) -> None:
        out.process = subprocess.Popen(
            out.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            **POPEN_KWARGS,
        )
        out.drain = threading.Thread(target=self._drain_stderr, args=(out,), daemon=True)
        out.writer = threading.Thread(target=self._write_loop, args=(out,), daemon=True)
        out.drain.start()
        out.writer.start()

    @staticmethod
    def _drain_stderr(out: _Output) -> None:
        assert out.process and out.process.stderr
        for raw in iter(out.process.stderr.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                out.messages.append(line)

    @staticmethod
    def _write_loop(out: _Output) -> None:
        assert out.process and out.process.stdin
        stdin = out.process.stdin
        while True:
            block = out.queue.get()
            if block is None:
                break
            if out.write_error:
                continue  # keep draining the queue
            try:
                stdin.write(block)
            except (BrokenPipeError, OSError, ValueError) as exc:
                out.write_error = str(exc)
        try:
            stdin.close()
        except Exception:
            pass

    # --------------------------------------------------------------- callback
    def _callback(self, indata, frames, time_info, status) -> None:  # PortAudio thread
        if status and getattr(status, "input_overflow", False):
            self.input_overflows += 1
        data = bytes(indata)
        for out in self._outputs:
            out.queue.put_nowait(data)
        self.frames_captured += frames
        samples = np.frombuffer(data, dtype=self.capture_format)
        if self.channels > 1:
            samples = samples.reshape(-1, self.channels).mean(axis=1)
        mono = samples.astype(np.float32) / _SCALE[self.capture_format]
        with self._lock:
            self._levels.append(mono)
            while len(self._levels) > self._levels_max:
                self._levels.popleft()

    # ------------------------------------------------------------------- stop
    def stop(self) -> RecordingResult:
        if not self.is_recording:
            raise RecorderError("No recording in progress.")
        stream, self._stream = self._stream, None
        try:
            stream.stop()
        finally:
            stream.close()
        end_time = now_local()

        results = []
        for out in self._outputs:
            out.queue.put(None)
        for out in self._outputs:
            results.append(self._finish(out, end_time))
        return RecordingResult(results, self.frames_captured, self.input_overflows, self.samplerate)

    def _finish(self, out: _Output, end_time) -> OutputResult:
        if out.writer:
            out.writer.join(timeout=60)
        proc = out.process
        rc = None
        if proc:
            try:
                rc = proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    rc = proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    rc = proc.wait()
                out.messages.append("KVSrecorder: FFmpeg did not exit in time and was terminated.")
        if out.drain:
            out.drain.join(timeout=5)
        if out.write_error:
            out.messages.append(f"KVSrecorder: error writing to FFmpeg: {out.write_error}")

        out.log.end = end_time
        out.log.frames_captured = self.frames_captured
        out.log.input_overflows = self.input_overflows
        out.log.ffmpeg_returncode = rc
        out.log.ffmpeg_messages = list(out.messages)
        forensic_log.finalize(out.log_path, out.log)
        ok = out.log.status != "FAILED" and rc == 0
        return OutputResult(
            path=out.path, log_path=out.log_path, ok=ok,
            sha256=out.log.sha256 if ok else None,
            size_bytes=out.log.size_bytes, returncode=rc, messages=list(out.messages),
        )

    def _abort(self) -> None:
        if self._stream is not None:
            try:
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        for out in self._outputs:
            out.queue.put(None)
            if out.process and out.process.poll() is None:
                try:
                    out.process.kill()
                except Exception:
                    pass

    def close(self) -> None:
        if self.is_recording:
            try:
                self.stop()
            except Exception:
                self._abort()
