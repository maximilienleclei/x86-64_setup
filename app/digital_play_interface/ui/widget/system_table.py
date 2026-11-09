"""Live compute resource table (CPU, GPU, VRAM, RAM), like a game overlay's.

Same format as the rank and backup tables; refreshed every second while shown.
"""

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QTableWidgetItem

from play.system_stats import Sample, SystemStats
from ..theme import TEXT_SECONDARY
from .info_table import InfoTable

REFRESH_MS = 1000
HEADERS = ["", "Load", "Used", "Temp", "Clock", "Power"]
WIDTHS = [0, 44, 88, 46, 70, 50]  # First column takes the rest of the table's width
# Row label colours: MangoHud's defaults
ROWS = [("CPU", "#2e97cb"), ("GPU", "#2e9762"), ("VRAM", "#ad64c1"), ("RAM", "#c26693")]
NONE = "—"


def _pct(value: float | None) -> str:
    return NONE if value is None else f"{value:.0f}%"


def _temp(value: float | None) -> str:
    return NONE if value is None else f"{value:.0f}°C"


def _clock(mhz: float | None) -> str:
    if mhz is None:
        return NONE
    return f"{mhz / 1000:.2f} GHz" if mhz >= 1000 else f"{mhz:.0f} MHz"


def _watts(value: float | None) -> str:
    return NONE if value is None else f"{value:.0f} W"


def _used(used: float | None, total: float | None) -> str:
    if used is None or total is None:
        return NONE
    return f"{used / 2**30:.1f}/{total / 2**30:.0f} GB"


def _share(used: float | None, total: float | None) -> float | None:
    return None if used is None or not total else 100 * used / total


class SystemTable(InfoTable):
    def __init__(self, width: int, parent=None):
        widths = [max(width - sum(WIDTHS[1:]), 40)] + WIDTHS[1:]
        super().__init__(HEADERS, widths, parent)
        self.setRowCount(len(ROWS))
        for row, (label, color) in enumerate(ROWS):
            item = QTableWidgetItem(label)
            item.setForeground(QColor(color))
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.setItem(row, 0, item)
            for col in range(1, len(HEADERS)):
                cell = QTableWidgetItem(NONE)
                cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.setItem(row, col, cell)

        self._stats = SystemStats()
        self._stats.sample()  # Loads are measured between two samples
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self._update_height()

    def refresh(self):
        s: Sample = self._stats.sample()
        values = [
            (_pct(s.cpu_load), NONE, _temp(s.cpu_temp), _clock(s.cpu_clock), _watts(s.cpu_power)),
            (_pct(s.gpu_load), NONE, _temp(s.gpu_temp), _clock(s.gpu_clock), _watts(s.gpu_power)),
            (_pct(_share(s.vram_used, s.vram_total)), _used(s.vram_used, s.vram_total),
             _temp(s.vram_temp), _clock(s.vram_clock), NONE),
            (_pct(_share(s.ram_used, s.ram_total)), _used(s.ram_used, s.ram_total), NONE, NONE, NONE),
        ]
        for row, cells in enumerate(values):
            for col, text in enumerate(cells, start=1):
                item = self.item(row, col)
                if item.text() != text:
                    item.setText(text)
                    item.setForeground(QColor(TEXT_SECONDARY) if text == NONE else self.palette().text().color())

    # Only sample while visible (the window hidden/minimized or a game running: no work)
    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)
