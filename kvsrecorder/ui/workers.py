"""Background workers (Qt threads)."""

from __future__ import annotations

import traceback

from PyQt6.QtCore import QThread, pyqtSignal

from kvsrecorder.report import generate_report


class ReportWorker(QThread):
    """Generates PDF reports for a list of files, one after the other.

    The worker only receives file paths: it never touches Qt widgets from
    the background thread.
    """

    progress = pyqtSignal(str)
    file_done = pyqtSignal(bool, str, str)   # ok, audio path, pdf path or error

    def __init__(self, paths: list[str], parent=None):
        super().__init__(parent)
        self._paths = list(paths)

    def run(self):
        total = len(self._paths)
        for i, path in enumerate(self._paths, 1):
            prefix = f"[{i}/{total}] " if total > 1 else ""
            try:
                pdf = generate_report(path, progress=lambda m: self.progress.emit(prefix + m))
                self.file_done.emit(True, path, str(pdf))
            except Exception as exc:
                traceback.print_exc()
                self.file_done.emit(False, path, str(exc))
