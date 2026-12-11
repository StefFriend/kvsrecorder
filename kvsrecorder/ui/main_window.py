"""Main application window."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtGui import QAction

from kvsrecorder import APP_NAME, APP_VERSION, forensic_log
from kvsrecorder.ffmpeg import FFmpegNotFound, available_encoders, ffmpeg_version, find_ffmpeg
from kvsrecorder.formats import (
    BITRATES,
    DEFAULT_BITRATE,
    DEFAULT_SAMPLE_RATE,
    SAMPLE_RATES,
    available_formats,
    codec_by_id,
)
from kvsrecorder.paths import default_output_dir, open_in_file_manager
from kvsrecorder.recorder import (
    AudioRecorder,
    InputDevice,
    OutputSpec,
    RecorderError,
    RecordingResult,
    list_input_devices,
)
from kvsrecorder.ui import theme
from kvsrecorder.ui.widgets import LevelMeter, WaveformView
from kvsrecorder.ui.workers import ReportWorker
from kvsrecorder.utils import format_duration, human_size

AUDIO_FILTER = "Audio Files (*.wav *.flac *.mp3 *.ogg *.opus *.m4a *.aac);;All Files (*)"


class _OutputControls:
    """Format / codec / bitrate combo boxes for one output."""

    def __init__(self, formats, on_change=None):
        self.formats = formats
        self.format = QtWidgets.QComboBox()
        self.codec = QtWidgets.QComboBox()
        self.bitrate = QtWidgets.QComboBox()
        self.format.addItems(list(formats))
        self.bitrate.addItems(BITRATES)
        self.bitrate.setCurrentText(DEFAULT_BITRATE)
        self.format.currentTextChanged.connect(self._refresh_codecs)
        self.codec.currentIndexChanged.connect(self._refresh_bitrate)
        if on_change:
            self.codec.currentIndexChanged.connect(on_change)
        self._refresh_codecs()

    def _refresh_codecs(self):
        self.codec.blockSignals(True)
        self.codec.clear()
        for opt in self.formats.get(self.format.currentText(), []):
            self.codec.addItem(opt.label, opt.id)
        self.codec.blockSignals(False)
        self.codec.setCurrentIndex(0)
        self._refresh_bitrate()

    def _refresh_bitrate(self):
        opt = self.codec_option()
        self.bitrate.setEnabled(bool(opt and opt.uses_bitrate))

    def codec_option(self):
        return codec_by_id(self.codec.currentData() or "")

    def spec(self) -> OutputSpec:
        opt = self.codec_option()
        return OutputSpec(self.format.currentText(), opt,
                          self.bitrate.currentText() if opt.uses_bitrate else None)

    def set_enabled(self, enabled: bool):
        self.format.setEnabled(enabled)
        self.codec.setEnabled(enabled)
        self.bitrate.setEnabled(enabled and bool(self.codec_option() and
                                                 self.codec_option().uses_bitrate))

    def save(self, s: QtCore.QSettings, prefix: str):
        s.setValue(f"{prefix}/format", self.format.currentText())
        s.setValue(f"{prefix}/codec", self.codec.currentData())
        s.setValue(f"{prefix}/bitrate", self.bitrate.currentText())

    def restore(self, s: QtCore.QSettings, prefix: str, default_format: str):
        fmt = s.value(f"{prefix}/format", default_format)
        if fmt in self.formats:
            self.format.setCurrentText(fmt)
        idx = self.codec.findData(s.value(f"{prefix}/codec", ""))
        if idx >= 0:
            self.codec.setCurrentIndex(idx)
        br = s.value(f"{prefix}/bitrate", DEFAULT_BITRATE)
        if br in BITRATES:
            self.bitrate.setCurrentText(br)


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        self.resize(820, 720)
        self.settings = QtCore.QSettings()

        self.ffmpeg_exe: str | None = None
        self.ffmpeg_error: str | None = None
        try:
            self.ffmpeg_exe = find_ffmpeg()
            encoders = set(available_encoders(self.ffmpeg_exe))
        except (FFmpegNotFound, Exception) as exc:  # noqa: B014
            self.ffmpeg_error = str(exc)
            encoders = None
        self.formats = available_formats(encoders)

        self.recorder = AudioRecorder(self.ffmpeg_exe) if self.ffmpeg_exe else None
        self.devices: list[InputDevice] = []
        self.last_outputs: list[str] = []
        self.report_worker: ReportWorker | None = None
        self.report_pending: list[str] = []
        self._tick = 0
        self._blink = False
        self._warned_failed: set[str] = set()

        self._build_ui()
        self._build_menu()
        self._restore_settings()
        self.refresh_devices()

        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._on_tick)

        if self.ffmpeg_error:
            self.record_btn.setEnabled(False)
            QtCore.QTimer.singleShot(0, lambda: QtWidgets.QMessageBox.critical(
                self, "FFmpeg not available", self.ffmpeg_error))

    # ----------------------------------------------------------------- layout
    def _build_ui(self):
        central = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(central)
        layout.setContentsMargins(10, 10, 10, 10)

        dev_row = QtWidgets.QHBoxLayout()
        dev_row.addWidget(QtWidgets.QLabel("Input Device:"))
        self.device_combo = QtWidgets.QComboBox()
        dev_row.addWidget(self.device_combo, 1)
        self.refresh_btn = QtWidgets.QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh_devices)
        dev_row.addWidget(self.refresh_btn)
        layout.addLayout(dev_row)

        settings_box = QtWidgets.QGroupBox("Audio Settings")
        form = QtWidgets.QFormLayout(settings_box)
        form.setContentsMargins(8, 14, 8, 8)
        form.setVerticalSpacing(6)
        self.out1 = _OutputControls(self.formats)
        self.sample_rate = QtWidgets.QComboBox()
        for sr in SAMPLE_RATES:
            self.sample_rate.addItem(f"{sr} Hz", sr)
        self.sample_rate.setCurrentIndex(SAMPLE_RATES.index(DEFAULT_SAMPLE_RATE))
        self.sample_rate.currentIndexChanged.connect(self._suggest_g711)
        form.addRow("Format:", self.out1.format)
        form.addRow("Codec:", self.out1.codec)
        form.addRow("Bitrate:", self.out1.bitrate)
        form.addRow("Sample Rate:", self.sample_rate)
        layout.addWidget(settings_box)

        self.dual_box = QtWidgets.QGroupBox("Dual Format Recording")
        self.dual_box.setCheckable(True)
        self.dual_box.setChecked(False)
        dual_form = QtWidgets.QFormLayout(self.dual_box)
        dual_form.setContentsMargins(8, 14, 8, 8)
        dual_form.setVerticalSpacing(6)
        self.out2 = _OutputControls(self.formats)
        if "mp3" in self.formats:
            self.out2.format.setCurrentText("mp3")
        dual_form.addRow("Second Format:", self.out2.format)
        dual_form.addRow("Second Codec:", self.out2.codec)
        dual_form.addRow("Second Bitrate:", self.out2.bitrate)
        layout.addWidget(self.dual_box)

        out_row = QtWidgets.QHBoxLayout()
        out_row.addWidget(QtWidgets.QLabel("Save to:"))
        self.output_path = QtWidgets.QLineEdit(str(default_output_dir()))
        out_row.addWidget(self.output_path, 1)
        self.browse_btn = QtWidgets.QPushButton("Browse")
        self.browse_btn.clicked.connect(self.browse_output_folder)
        out_row.addWidget(self.browse_btn)
        layout.addLayout(out_row)

        status_row = QtWidgets.QHBoxLayout()
        self.rec_indicator = QtWidgets.QLabel("●")
        self.rec_indicator.setFixedWidth(30)
        self.rec_indicator.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._set_indicator(False)
        self.time_display = QtWidgets.QLabel("00:00:00.000")
        self.time_display.setStyleSheet("font-size: 22px; font-weight: bold;")
        self.time_display.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.file_status = QtWidgets.QLabel("Not recording")
        self.file_status.setStyleSheet("font-style: italic; color: gray;")
        status_row.addWidget(self.rec_indicator)
        status_row.addWidget(self.time_display)
        status_row.addWidget(self.file_status, 1)
        layout.addLayout(status_row)

        btn_row = QtWidgets.QHBoxLayout()
        self.record_btn = QtWidgets.QPushButton("Start Recording")
        self.record_btn.setObjectName("recordButton")
        self.record_btn.clicked.connect(self.toggle_recording)
        self.folder_btn = QtWidgets.QPushButton("Open Destination Folder")
        self.folder_btn.clicked.connect(self.open_destination_folder)
        btn_row.addWidget(self.record_btn, 2)
        btn_row.addWidget(self.folder_btn, 1)
        layout.addLayout(btn_row)

        viz_box = QtWidgets.QGroupBox("Real-Time Visualization")
        viz = QtWidgets.QHBoxLayout(viz_box)
        viz.setContentsMargins(8, 14, 8, 8)
        self.meter = LevelMeter()
        self.waveform = WaveformView()
        viz.addWidget(self.meter)
        viz.addWidget(self.waveform, 1)
        layout.addWidget(viz_box, 1)

        self.report_progress = QtWidgets.QProgressBar()
        self.report_progress.setRange(0, 0)
        self.report_progress.setVisible(False)
        self.report_status = QtWidgets.QLabel("")
        self.report_status.setWordWrap(True)
        layout.addWidget(self.report_progress)
        layout.addWidget(self.report_status)

        self.setCentralWidget(central)
        self.statusBar().showMessage("Ready for recording")
        self._settings_widgets = [
            self.device_combo, self.refresh_btn, self.sample_rate, self.dual_box,
            self.output_path, self.browse_btn,
        ]

    def _build_menu(self):
        file_menu = self.menuBar().addMenu("File")
        for text, slot, shortcut in (
            ("Generate Report...", self.choose_report_file, "Ctrl+R"),
            ("Verify File Integrity...", self.verify_file, "Ctrl+I"),
            ("Open Recordings Folder", self.open_destination_folder, None),
        ):
            act = QAction(text, self)
            act.triggered.connect(slot)
            if shortcut:
                act.setShortcut(QtGui.QKeySequence(shortcut))
            file_menu.addAction(act)
        file_menu.addSeparator()
        exit_act = QAction("Exit", self)
        exit_act.setShortcut(QtGui.QKeySequence.StandardKey.Quit)
        exit_act.triggered.connect(self.close)
        file_menu.addAction(exit_act)

        help_menu = self.menuBar().addMenu("Help")
        about = QAction("About", self)
        about.triggered.connect(self.show_about)
        help_menu.addAction(about)

    # --------------------------------------------------------------- settings
    def _restore_settings(self):
        s = self.settings
        self.out1.restore(s, "output1", "wav")
        self.out2.restore(s, "output2", "mp3")
        self.dual_box.setChecked(s.value("dual/enabled", False, type=bool))
        idx = self.sample_rate.findData(s.value("samplerate", DEFAULT_SAMPLE_RATE, type=int))
        if idx >= 0:
            self.sample_rate.setCurrentIndex(idx)
        folder = s.value("output_dir", "")
        if folder:
            self.output_path.setText(folder)
        geom = s.value("geometry")
        if geom is not None:
            self.restoreGeometry(geom)

    def _save_settings(self):
        s = self.settings
        self.out1.save(s, "output1")
        self.out2.save(s, "output2")
        s.setValue("dual/enabled", self.dual_box.isChecked())
        s.setValue("samplerate", self.sample_rate.currentData())
        s.setValue("output_dir", self.output_path.text())
        s.setValue("device", self.device_combo.currentText())
        s.setValue("geometry", self.saveGeometry())

    # ---------------------------------------------------------------- devices
    def refresh_devices(self):
        previous = self.device_combo.currentText() or self.settings.value("device", "")
        self.device_combo.clear()
        try:
            self.devices = list_input_devices()
        except Exception as exc:
            self.devices = []
            self.statusBar().showMessage(f"Audio subsystem error: {exc}")
        for dev in self.devices:
            self.device_combo.addItem(dev.label, dev.index)
        if not self.devices:
            self.device_combo.addItem("No input devices found", None)
        idx = self.device_combo.findText(previous) if previous else -1
        if idx < 0:
            idx = next((i for i, d in enumerate(self.devices) if d.is_default), 0)
        self.device_combo.setCurrentIndex(idx)

    def _selected_device(self) -> InputDevice | None:
        index = self.device_combo.currentData()
        return next((d for d in self.devices if d.index == index), None)

    def _suggest_g711(self):
        """At 8 kHz, telephone-band G.711 is the usual choice for WAV."""
        if self.sample_rate.currentData() == 8000 and self.out1.format.currentText() == "wav":
            idx = self.out1.codec.findData("pcm_alaw")
            if idx >= 0:
                self.out1.codec.setCurrentIndex(idx)

    def browse_output_folder(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Select Save Folder", self.output_path.text())
        if folder:
            self.output_path.setText(folder)

    # -------------------------------------------------------------- recording
    def toggle_recording(self):
        if self.recorder and self.recorder.is_recording:
            self.stop_recording()
        else:
            self.start_recording()

    def _set_settings_enabled(self, enabled: bool):
        for w in self._settings_widgets:
            w.setEnabled(enabled)
        self.out1.set_enabled(enabled)
        self.out2.set_enabled(enabled)

    def _set_indicator(self, on: bool):
        self.rec_indicator.setStyleSheet(
            f"font-size: 24px; color: {theme.RED if on else 'gray'};")

    def start_recording(self):
        if not self.recorder:
            return
        specs = [self.out1.spec()]
        if self.dual_box.isChecked():
            specs.append(self.out2.spec())
        device = self._selected_device()
        if device is None and not self.devices:
            QtWidgets.QMessageBox.warning(self, "No input device",
                                          "No audio input device is available.")
            return
        try:
            paths = self.recorder.start(
                self.output_path.text().strip() or str(default_output_dir()),
                specs, int(self.sample_rate.currentData()), device=device,
            )
        except RecorderError as exc:
            QtWidgets.QMessageBox.critical(self, "Unable to start recording", str(exc))
            self.statusBar().showMessage("Error: recording not started")
            return

        self.last_outputs = paths
        self._save_settings()
        self._set_settings_enabled(False)
        self.record_btn.setText("Stop Recording")
        self.record_btn.setProperty("recording", True)
        self.record_btn.style().polish(self.record_btn)
        self.meter.reset()
        self.waveform.clear()
        self.file_status.setText("Starting...")
        self.file_status.setStyleSheet(f"color: {theme.AMBER}; font-weight: bold;")
        names = " + ".join(os.path.basename(p) for p in paths)
        self.statusBar().showMessage(f"Recording: {names}  ({self.recorder.capture_format} capture)")
        self._tick = 0
        self._warned_failed = set()
        self.timer.start()

    def stop_recording(self):
        if not (self.recorder and self.recorder.is_recording):
            return
        self.timer.stop()
        self._set_indicator(False)
        self.file_status.setText("Finalising files and computing SHA-256...")
        self.file_status.setStyleSheet(f"color: {theme.PRIMARY}; font-weight: bold;")
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
        QtWidgets.QApplication.processEvents()
        try:
            result = self.recorder.stop()
        except RecorderError as exc:
            result = None
            QtWidgets.QMessageBox.warning(self, "Warning", f"Problem stopping recording:\n{exc}")
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()

        self.record_btn.setText("Start Recording")
        self.record_btn.setProperty("recording", False)
        self.record_btn.style().polish(self.record_btn)
        self._set_settings_enabled(True)
        if result is not None:
            self._report_result(result)

    def _report_result(self, result: RecordingResult):
        ok_files = [o for o in result.outputs if o.ok]
        failed = [o for o in result.outputs if not o.ok]
        self.time_display.setText(format_duration(result.duration_s))

        if failed:
            details = "\n\n".join(
                f"{os.path.basename(o.path)} (exit code {o.returncode}):\n"
                + ("\n".join(o.messages[-8:]) or "no FFmpeg output")
                for o in failed)
            QtWidgets.QMessageBox.warning(
                self, "Recording error",
                "One or more files were not written correctly.\n\n" + details
                + "\n\nSee the _log.txt file next to each recording for details.")
        if result.input_overflows:
            QtWidgets.QMessageBox.warning(
                self, "Audio data lost",
                f"The audio input reported {result.input_overflows} overflow(s): some audio "
                "buffers were lost during capture. This is recorded in the log file.\n\n"
                "Close other applications or choose a different input device / host API "
                "and repeat the recording if the sample must be complete.")

        if not ok_files:
            self.file_status.setText("Recording failed")
            self.file_status.setStyleSheet(f"color: {theme.RED}; font-weight: bold;")
            self.statusBar().showMessage("Error: recording was not saved")
            return

        self.file_status.setText(
            "Saved: " + ", ".join(os.path.basename(o.path) for o in ok_files))
        self.file_status.setStyleSheet(f"color: {theme.GREEN}; font-weight: bold;")
        self.statusBar().showMessage(
            "SHA-256 " + "  |  ".join(f"{os.path.basename(o.path)}: {o.sha256[:16]}..."
                                       for o in ok_files))
        reply = QtWidgets.QMessageBox.question(
            self, "Generate Report",
            "Recording saved. Generate a PDF report"
            + (" for each file?" if len(ok_files) > 1 else "?"))
        if reply == QtWidgets.QMessageBox.StandardButton.Yes:
            self.queue_reports([o.path for o in ok_files])

    def _on_tick(self):
        if not (self.recorder and self.recorder.is_recording):
            return
        self._tick += 1
        self.time_display.setText(format_duration(self.recorder.elapsed()))
        audio = self.recorder.recent_audio()
        if audio.size:
            block = audio[-int(self.recorder.samplerate * 0.05):]
            self.meter.set_peak(float(np.max(np.abs(block))) if block.size else 0.0)
            self.waveform.set_data(audio)
        if self._tick % 10 == 0:
            self._blink = not self._blink
            self._set_indicator(self._blink)
            sizes = []
            for p in self.recorder.output_paths:
                try:
                    sizes.append(human_size(os.path.getsize(p)))
                except OSError:
                    sizes.append("0 B")
            growing = any(s != "0 B" for s in sizes)
            self.file_status.setText("Recording: " + " + ".join(sizes))
            color = theme.GREEN if growing else theme.AMBER
            failed = [p for p in self.recorder.failed_outputs() if p not in self._warned_failed]
            if self.recorder.failed_outputs():
                color = theme.RED
                self.file_status.setText(self.file_status.text() + "  — ENCODER STOPPED")
            self.file_status.setStyleSheet(f"color: {color}; font-weight: bold;")
            if failed:
                self._warned_failed.update(failed)
                self.statusBar().showMessage(
                    "FFmpeg stopped unexpectedly for: "
                    + ", ".join(os.path.basename(p) for p in failed)
                    + ". Stop the recording to see the details.")

    # ---------------------------------------------------------------- reports
    def choose_report_file(self):
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Select Audio File(s) for Report", self.output_path.text(), AUDIO_FILTER)
        if files:
            self.queue_reports(files)

    def queue_reports(self, paths: list[str]):
        self.report_pending.extend(paths)
        if self.report_worker is None:
            self._start_next_reports()

    def _start_next_reports(self):
        if not self.report_pending:
            self.report_progress.setVisible(False)
            return
        batch, self.report_pending = self.report_pending, []
        self.report_progress.setVisible(True)
        self.report_status.setStyleSheet("")
        self.report_worker = ReportWorker(batch, self)
        self.report_worker.progress.connect(self.report_status.setText)
        self.report_worker.file_done.connect(self._on_report_done)
        self.report_worker.finished.connect(self._on_reports_finished)
        self.report_worker.start()

    def _on_report_done(self, ok: bool, audio: str, message: str):
        if ok:
            self.report_status.setText(f"Report saved: {message}")
            self.report_status.setStyleSheet(f"color: {theme.GREEN};")
        else:
            self.report_status.setText(f"Report error for {os.path.basename(audio)}: {message}")
            self.report_status.setStyleSheet(f"color: {theme.RED};")

    def _on_reports_finished(self):
        self.report_worker = None
        self._start_next_reports()

    # -------------------------------------------------------------- integrity
    def verify_file(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Select Recording to Verify", self.output_path.text(), AUDIO_FILTER)
        if not path:
            return
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
        try:
            res = forensic_log.verify(path)
        except OSError as exc:
            QtWidgets.QApplication.restoreOverrideCursor()
            QtWidgets.QMessageBox.critical(self, "Verification error", str(exc))
            return
        QtWidgets.QApplication.restoreOverrideCursor()
        body = f"File: {path}\n\nSHA-256 (now):\n{res.actual}\n\n"
        if res.matches is None:
            body += ("No recording log with a SHA-256 value was found next to the file."
                     if not res.log_path else f"The log {res.log_path} has no SHA-256 value.")
            QtWidgets.QMessageBox.information(self, "File Integrity", body)
        elif res.matches:
            body += f"SHA-256 in log:\n{res.expected}\n\nRESULT: MATCH - the file is unchanged."
            QtWidgets.QMessageBox.information(self, "File Integrity", body)
        else:
            body += (f"SHA-256 in log:\n{res.expected}\n\n"
                     "RESULT: MISMATCH - the file differs from the one recorded.")
            QtWidgets.QMessageBox.critical(self, "File Integrity", body)

    # ------------------------------------------------------------------- misc
    def open_destination_folder(self):
        folder = Path(self.output_path.text())
        if not folder.exists():
            QtWidgets.QMessageBox.information(
                self, "Folder not found",
                "The destination folder does not exist yet. It will be created at the first recording.")
            return
        open_in_file_manager(folder)

    def show_about(self):
        ff = (f"{ffmpeg_version(self.ffmpeg_exe)}<br><small>{self.ffmpeg_exe}</small>"
              if self.ffmpeg_exe else "not available")
        QtWidgets.QMessageBox.about(
            self, f"About {APP_NAME}",
            f"<h2>{APP_NAME} v{APP_VERSION}</h2>"
            "<p>Known Voice Samples Recorder: forensic-grade recording of voice samples "
            "with SHA-256 integrity logs and PDF reports.</p>"
            f"<p><b>FFmpeg:</b> {ff}</p>"
            "<p>Licensed under the GNU General Public License v3.0.<br>"
            "<a href='https://github.com/StefFriend/kvsrecorder'>"
            "github.com/StefFriend/kvsrecorder</a></p>")

    def closeEvent(self, event: QtGui.QCloseEvent):
        if self.recorder and self.recorder.is_recording:
            reply = QtWidgets.QMessageBox.question(
                self, "Recording in progress",
                "A recording is in progress. Stop it, save the files and quit?")
            if reply != QtWidgets.QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.timer.stop()
            try:
                self.recorder.stop()
            except RecorderError:
                pass
        if self.report_worker is not None:
            self.report_status.setText("Waiting for the report in progress to finish...")
            QtWidgets.QApplication.processEvents()
            self.report_worker.wait()
        self._save_settings()
        if self.recorder:
            self.recorder.close()
        event.accept()
