"""Custom real-time widgets drawn with QPainter.

Earlier versions rendered the live waveform with matplotlib into a PNG file
every 50 ms and reloaded it: slow, and it wrote to a ``temp`` folder in the
current directory (read-only inside a packaged macOS app).
"""

from __future__ import annotations

import time

import numpy as np
from PyQt6 import QtCore, QtGui, QtWidgets

FLOOR_DB = -60.0


class LevelMeter(QtWidgets.QWidget):
    """Vertical peak meter in dBFS with peak hold."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(64, 160)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed,
                           QtWidgets.QSizePolicy.Policy.Expanding)
        self._level_db = FLOOR_DB
        self._hold_db = FLOOR_DB
        self._hold_t = 0.0
        self._last_t = time.monotonic()
        self._clip = False

    def reset(self):
        self._level_db = self._hold_db = FLOOR_DB
        self._clip = False
        self.update()

    def set_peak(self, peak: float):
        now = time.monotonic()
        dt = now - self._last_t
        self._last_t = now
        db = 20 * np.log10(peak) if peak > 0 else FLOOR_DB
        db = max(FLOOR_DB, min(0.0, db))
        # fast attack, 24 dB/s release
        self._level_db = db if db > self._level_db else max(db, self._level_db - 24 * dt)
        if db >= self._hold_db or now - self._hold_t > 1.5:
            self._hold_db, self._hold_t = db, now
        if peak >= 0.999:
            self._clip = True
        self.update()

    def _y(self, db: float, top: int, height: int) -> int:
        return top + int(round((db / FLOOR_DB) * height))

    def paintEvent(self, _event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, False)
        w, h = self.width(), self.height()
        scale_w = 30
        bar = QtCore.QRect(scale_w, 14, w - scale_w - 4, h - 20)
        top, height = bar.top(), bar.height()

        # clip LED
        p.fillRect(QtCore.QRect(bar.left(), 2, bar.width(), 8),
                   QtGui.QColor("#e63946" if self._clip else "#dadce0"))

        p.fillRect(bar, QtGui.QColor("#202124"))
        y_level = self._y(self._level_db, top, height)
        zones = [(-60.0, -18.0, "#34a853"), (-18.0, -6.0, "#fbbc04"), (-6.0, 0.0, "#e63946")]
        for lo, hi, color in zones:
            y_lo, y_hi = self._y(lo, top, height), self._y(hi, top, height)
            y_start = max(y_hi, y_level)
            if y_start < y_lo:
                p.fillRect(QtCore.QRect(bar.left(), y_start, bar.width(), y_lo - y_start),
                           QtGui.QColor(color))
        if self._hold_db > FLOOR_DB:
            y_hold = self._y(self._hold_db, top, height)
            p.fillRect(QtCore.QRect(bar.left(), y_hold, bar.width(), 2), QtGui.QColor("white"))

        p.setPen(QtGui.QColor("#5f6368"))
        font = p.font()
        font.setPointSizeF(7.5)
        p.setFont(font)
        for db in (0, -6, -12, -18, -24, -36, -48, -60):
            y = self._y(db, top, height)
            p.drawLine(scale_w - 4, y, scale_w - 1, y)
            p.drawText(QtCore.QRect(0, y - 6, scale_w - 6, 12),
                       int(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter),
                       str(db))
        p.end()


class WaveformView(QtWidgets.QWidget):
    """Scrolling min/max waveform of the most recent audio."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(160)
        self._data = np.zeros(0, dtype=np.float32)
        self._placeholder = "Waveform will appear here during recording"

    def clear(self):
        self._data = np.zeros(0, dtype=np.float32)
        self.update()

    def set_data(self, data: np.ndarray):
        self._data = data
        self.update()

    def paintEvent(self, _event):
        p = QtGui.QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QtGui.QColor("white"))
        p.setPen(QtGui.QColor("#dadce0"))
        p.drawRect(0, 0, w - 1, h - 1)
        mid = h / 2
        p.drawLine(1, int(mid), w - 2, int(mid))
        if self._data.size == 0:
            p.setPen(QtGui.QColor("#9aa0a6"))
            p.drawText(self.rect(), int(QtCore.Qt.AlignmentFlag.AlignCenter), self._placeholder)
            p.end()
            return
        cols = max(1, w - 2)
        d = self._data
        bucket = max(1, d.size // cols)
        usable = d[-bucket * cols:] if d.size >= bucket * cols else d
        n = usable.size // bucket
        if n == 0:
            p.end()
            return
        blocks = usable[: n * bucket].reshape(n, bucket)
        lo, hi = blocks.min(axis=1), blocks.max(axis=1)
        x0 = 1 + (cols - n)
        p.setPen(QtGui.QColor("#4CAF50"))
        amp = (h / 2) - 4
        for i in range(n):
            y1 = int(mid - hi[i] * amp)
            y2 = int(mid - lo[i] * amp)
            p.drawLine(x0 + i, y1, x0 + i, max(y1, y2))
        p.end()
