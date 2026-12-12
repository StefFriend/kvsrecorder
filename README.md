# KVSrecorder - Known Voice Samples Recorder

![License](https://img.shields.io/badge/License-GNU%20GPLv3-green)
![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![PyQt6](https://img.shields.io/badge/GUI-PyQt6-brightgreen)
![Platforms](https://img.shields.io/badge/Platforms-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey)

KVSrecorder records **known voice samples** for forensic speaker comparison
and voice analysis. Every recording comes with a chain-of-custody log
(SHA-256, timestamps with time zone, device and encoder details) and,
on request, a PDF report with technical metadata, signal statistics,
waveform and spectrogram.

## Download

Ready-to-use packages are on the
[Releases page](https://github.com/StefFriend/kvsrecorder/releases).
FFmpeg is included: nothing else needs to be installed.

| System | File |
|---|---|
| Windows 10/11 (64-bit) | `KVSrecorder-<version>-windows-x64.zip`: unzip and run `KVSrecorder.exe` |
| macOS 11+ Apple Silicon (M1/M2/M3/M4) | `KVSrecorder-<version>-macos-arm64.dmg` |
| macOS 11+ Intel | `KVSrecorder-<version>-macos-x64.dmg` |

`SHA256SUMS.txt` lists the checksums of all packages.

**First launch on macOS.** The app is not notarised by Apple, so macOS blocks
it the first time. Drag it to *Applications*, try to open it, then go to
*System Settings > Privacy & Security* and click **Open Anyway**
(on macOS 14 and earlier you can also right-click the app and choose *Open*).
Alternatively: `xattr -dr com.apple.quarantine /Applications/KVSrecorder.app`.
Allow microphone access when asked.

**First launch on Windows.** SmartScreen may warn about an unrecognised app:
click *More info > Run anyway*.

## Features

- Recording in WAV (PCM 16/24-bit, 32-bit float, G.711 A-law/µ-law),
  FLAC (16/24-bit), MP3, Ogg Vorbis/Opus and M4A (AAC)
- Dual-format recording from the same capture (e.g. WAV + MP3)
- Sample rates from 8 kHz to 96 kHz; capture precision follows the
  output bit depth (real 24-bit and float files)
- Real-time peak meter (dBFS, peak hold, clip indicator) and waveform
- Recording log per file with SHA-256, written at start and finalised at stop
- Detection and logging of lost audio buffers (input overflows)
- Recordings are never overwritten
- PDF reports with metadata read from the file, integrity check against the
  log, peak/RMS dBFS, crest factor, DC offset, clipped samples, waveform and
  spectrogram
- *Verify File Integrity*: recomputes the SHA-256 and compares it with the log

## Output files

For a recording started at 2026-12-11 10:30:00 in WAV + MP3:

```
rec_20261211-103000.wav            primary recording
rec_20261211-103000_log.txt        its recording log
rec_20261211-103000_2.mp3          second format
rec_20261211-103000_2_log.txt      its recording log
rec_20261211-103000_report.pdf     report (optional)
```

The log contains: file name, path, size, SHA-256; start/end time in local
time with UTC offset and in UTC; wall-clock and captured audio duration;
captured frames; input overflows; input device and host API; sample rate,
channels and capture sample format; container, codec, bit depth, bitrate;
FFmpeg path, version, full command line, exit code and messages; operating
system, host name, user and software version.

## Running from source

Requires Python 3.10+.

```bash
git clone https://github.com/StefFriend/kvsrecorder.git
cd kvsrecorder
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

On Linux, install PortAudio first (`sudo apt install libportaudio2`).
FFmpeg comes with the `imageio-ffmpeg` package; to use a different build set
`KVSRECORDER_FFMPEG=/path/to/ffmpeg`.

Command-line options: `--version`, `--self-test [result.json]` (headless check
of FFmpeg, PortAudio and a full synthetic record/report cycle).

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

The tests run complete recordings through FFmpeg using a simulated input
device, so no microphone is needed.

```
kvsrecorder/
  recorder.py      capture engine (sounddevice -> FFmpeg), no GUI code
  ffmpeg.py        FFmpeg discovery, encoders, command building, probing
  formats.py       formats/codecs table
  forensic_log.py  recording logs and integrity verification
  report.py        analysis and PDF report
  selftest.py      headless self-test
  ui/              PyQt6 interface (main window, meter, waveform, workers)
packaging/         PyInstaller spec and icons
tests/             pytest suite
```

### Building the packages

Builds run on GitHub Actions (`.github/workflows/release.yml`):

1. Update `__version__` in `kvsrecorder/__init__.py` and `CHANGELOG.md`, then commit.
2. Publish, in one of these ways:
   - **Web:** *Actions > Release > Run workflow*, tick **Publish**, *Run workflow*.
     The tag `v<version>` is created automatically.
   - **Web:** *Releases > Draft a new release*, create tag `v<version>`, *Publish*.
     The packages are attached when the build finishes (about 15 minutes).
   - **Terminal:** `git tag v1.1.0 && git push origin v1.1.0`
3. The workflow runs the tests, builds Windows and macOS (arm64 + Intel)
   packages, self-tests each packaged app and publishes them with
   `SHA256SUMS.txt`.

To build without publishing, push to a `release-*` branch or run the workflow
without ticking *Publish*: the packages are attached to the run as artifacts.

Local build: `pip install -r requirements-dev.txt` then
`pyinstaller packaging/kvsrecorder.spec --noconfirm --clean`.

## Author

**Stefano Antonio Amico** - DIEEI, University of Catania  
GitHub: [@StefFriend](https://github.com/StefFriend)

## License

Copyright (C) 2025-2026 Stefano Antonio Amico

GNU General Public License v3.0 - see [LICENSE](LICENSE).
The packages include FFmpeg (GPL build) from
[imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg).

## Acknowledgements

[PyQt6](https://www.riverbankcomputing.com/software/pyqt/),
[FFmpeg](https://ffmpeg.org/),
[python-sounddevice](https://python-sounddevice.readthedocs.io/) / PortAudio,
[NumPy](https://numpy.org/), [Matplotlib](https://matplotlib.org/),
[fpdf2](https://py-pdf.github.io/fpdf2/).
