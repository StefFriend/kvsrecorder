# Changelog

## 1.1.0

### Forensic integrity fixes
- **Final SHA-256 in the log is now always the hash of the finished file.**
  Previously the log was created while FFmpeg was starting; if the output
  file already existed at that moment, the hash of the partial file stayed
  in the log because the final update only replaced the text `File not found`.
  The log is now rewritten in full when the recording stops.
- **24-bit and 32-bit float WAV now contain real 24/32-bit samples.** Audio
  used to be captured at 16 bits and padded. Capture precision now matches
  the highest-resolution output (int16, int32 or float32).
- **Recordings are never overwritten.** Files are named uniquely and FFmpeg
  runs with `-n` instead of `-y`.
- **Long recordings no longer risk stalling.** FFmpeg's stderr was never
  read; its progress output could fill the pipe after some minutes and block
  the encoder (and the audio callback). FFmpeg now runs quietly with a
  dedicated drain thread, and audio is written by a writer thread instead of
  inside the real-time audio callback.
- **Lost audio is disclosed.** PortAudio input overflows are counted, shown
  to the user and written in the log.
- **Reports describe the analysed file, not the GUI settings.** Codec, bit
  depth, sample rate and bitrate are read from the file with FFmpeg.
- Log timestamps include the UTC offset and a UTC copy; the log also records
  input device, host API, capture format, FFmpeg path, version, exit code and
  messages, OS, host name and user.

### New
- Windows and macOS (Apple Silicon and Intel) packages with FFmpeg bundled,
  built by GitHub Actions on every `v*` tag.
- *File > Verify File Integrity*: recomputes SHA-256 and compares it with
  the recording log (also works with 1.0.x logs).
- Reports include an integrity check against the log, peak/RMS dBFS, crest
  factor, DC offset and clipped-sample count; PDF supports non-Latin file names.
- Sample rates 16000 and 22050 Hz; FLAC 24-bit; Opus bitrates clamped to
  the encoder limit.
- Only codecs actually supported by the FFmpeg in use are listed.
- An encoder that stops during recording is flagged immediately.
- Settings (formats, sample rate, folder, device, window) are remembered.
- `--self-test` and `--version` command-line options.

### Changed
- Code reorganised as the `kvsrecorder` package (recorder engine, FFmpeg,
  formats, logs and reports are GUI-independent and covered by tests).
- `sounddevice` replaces PyAudio (prebuilt PortAudio on Windows/macOS).
- `librosa` removed: decoding through FFmpeg, spectrogram with NumPy, so
  the packaged app is smaller and has no numba/llvmlite.
- `fpdf2` replaces the unmaintained PyFPDF.
- Live waveform and level meter drawn natively (no PNG written every 50 ms).
- Default output folder is `Documents/KVSrecorder` instead of the current
  directory (which is read-only inside a macOS app bundle).
- Log files are named `<recording>_log.txt` (were `<recording>_log`).
- Vorbis uses VBR quality 4: fixed bitrates fail at many sample rates.

## 1.0.1
- Initial public version.
