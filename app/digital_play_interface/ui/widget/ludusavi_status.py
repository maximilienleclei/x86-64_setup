"""Ludusavi save backup status section (current status + history)."""

from datetime import datetime
from enum import Enum, auto

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QHeaderView, QLabel, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..theme import TEXT, TEXT_SECONDARY

MAX_HISTORY = 5


class LudusaviStatus(Enum):
    """Save backup status states."""
    NO_BACKUP = auto()
    SYNCED = auto()
    LOCAL_NEWER = auto()
    BACKUP_NEWER = auto()
    CONFLICT = auto()
    BACKING_UP = auto()
    RESTORING = auto()
    FAILED = auto()


STATUS_STYLES = {
    LudusaviStatus.NO_BACKUP: (TEXT_SECONDARY, "No backup"),
    LudusaviStatus.SYNCED: ("#27AE60", "Synced"),
    LudusaviStatus.LOCAL_NEWER: ("#F39C12", "Local newer"),
    LudusaviStatus.BACKUP_NEWER: ("#3498DB", "Backup newer"),
    LudusaviStatus.CONFLICT: ("#E74C3C", "Conflict"),
    LudusaviStatus.BACKING_UP: ("#F39C12", "Backing up..."),
    LudusaviStatus.RESTORING: ("#3498DB", "Restoring..."),
    LudusaviStatus.FAILED: ("#E74C3C", "Failed"),
}


class BackupSection(QWidget):
    """Save backup section styled like the rank table.

    Header shows the current status; rows below list recent status
    history (newest first). Activating it retries a failed backup or
    opens conflict resolution.
    """

    retry_requested = pyqtSignal()
    conflict_clicked = pyqtSignal()

    WIDTH = 200
    _ROW_HEIGHT = 30
    _TABLE_STYLE = """
        QTableWidget::item { padding: 0px 8px; margin: 0px; }
        QTableWidget, QTableWidget > QWidget {
            alternate-background-color: rgba(45, 45, 45, 170);
            background-color: rgba(26, 26, 26, 140);
            border: none;
        }
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._status = LudusaviStatus.NO_BACKUP
        self._history: list[tuple[str, str]] = []
        self._focused = False

        self.setObjectName("BackupSection")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(self.WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)

        self._header = QLabel()
        self._header.setFixedHeight(self._ROW_HEIGHT - 4)
        self._header.setTextFormat(Qt.TextFormat.RichText)
        self._header.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._header.setStyleSheet(
            f"QLabel {{ background-color: rgba(45, 45, 45, 200); color: {TEXT};"
            " font-weight: bold; padding: 0px 8px; }"
        )
        layout.addWidget(self._header)

        self._table = QTableWidget(0, 2)
        self._table.horizontalHeader().setVisible(False)
        self._table.verticalHeader().setVisible(False)
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.verticalHeader().setDefaultSectionSize(self._ROW_HEIGHT)
        self._table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._table.setShowGrid(False)
        self._table.setAlternatingRowColors(True)
        self._table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._table.setStyleSheet(self._TABLE_STYLE)
        # Clicks anywhere on the section activate it
        self._table.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self._table)

        self._update_display()

    def set_history(self, history: list[tuple[str, str]]):
        """Load history from storage. Entries are (iso_timestamp, status_text)."""
        self._history = history[-MAX_HISTORY:]
        self._update_display()

    def set_status(self, status: LudusaviStatus) -> str | None:
        """Update status. Returns status text if a new entry was added."""
        self._status = status
        _, text = STATUS_STYLES[status]
        added = None
        # "No backup" is a state, not an event worth listing in the history
        if status != LudusaviStatus.NO_BACKUP and (not self._history or self._history[-1][1] != text):
            self._history.append((datetime.now().isoformat(), text))
            self._history = self._history[-MAX_HISTORY:]
            added = text
        self._update_display()
        return added

    def set_focused(self, focused: bool):
        """Gamepad focus highlight."""
        self._focused = focused
        self._update_frame()

    def _format_timestamp(self, iso_ts: str) -> str:
        try:
            dt = datetime.fromisoformat(iso_ts)
            return dt.strftime("%b %d %H:%M")
        except (ValueError, TypeError):
            return iso_ts

    def _update_frame(self):
        border = TEXT if self._focused else "transparent"
        self.setStyleSheet(
            f"#BackupSection {{ background: transparent; border: 1px solid {border}; border-radius: 2px; }}"
        )

    def _update_display(self):
        color, text = STATUS_STYLES[self._status]
        hint = {LudusaviStatus.FAILED: "  (retry)", LudusaviStatus.CONFLICT: "  (resolve)"}.get(self._status, "")
        self._header.setText(
            f"Backup&nbsp;&nbsp;<span style='color:{color}'>● {text}</span>"
            f"<span style='color:{TEXT_SECONDARY}; font-weight:normal'>{hint}</span>"
        )

        rows = list(reversed(self._history))
        self._table.setRowCount(len(rows))
        status_colors = {t: c for c, t in STATUS_STYLES.values()}
        for row, (ts, status_text) in enumerate(rows):
            when = QTableWidgetItem(self._format_timestamp(ts))
            when.setForeground(QColor(TEXT_SECONDARY))
            self._table.setItem(row, 0, when)
            item = QTableWidgetItem(status_text)
            item.setForeground(QColor(status_colors.get(status_text, TEXT)))
            self._table.setItem(row, 1, item)
        self._table.setFixedHeight(self._ROW_HEIGHT * len(rows))
        self._table.setVisible(bool(rows))
        self._update_frame()
        self.adjustSize()

    def activate(self):
        """Trigger the status action (retry or conflict resolution)."""
        if self._status == LudusaviStatus.FAILED:
            self.retry_requested.emit()
        elif self._status == LudusaviStatus.CONFLICT:
            self.conflict_clicked.emit()

    def mousePressEvent(self, event):
        self.activate()
        super().mousePressEvent(event)
