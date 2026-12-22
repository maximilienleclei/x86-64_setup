"""The games a place has (play/place_games.py): opened by picking the place's row in the storage panel, over the
backup and rank tables beside it; the largest first, whatever their platform, each with its size there and Delete.

Delete is pressed twice (Confirm; a bundle of 3 games: Delete ×3), and does what the storage panel's does
(StorageService.remove(): a game Proton Drive has is only taken off that machine). Greyed out while a storage job
runs, and for the game being played. A job that failed says why in the title.

Mouse: a row's Delete; ✕, or the place's row again, closes the list. Controller / keyboard (GameDetail passes them
on): Right from the storage panel comes here; Up / Down; A is Delete, then Confirm; B lets go of Confirm, else goes
back to the place's row, as Left does.
"""

import threading
from pathlib import Path

from PyQt6.QtCore import QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import (
    QHBoxLayout, QHeaderView, QLabel, QPushButton, QSizePolicy, QStyledItemDelegate, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from play import devices, storage
from play.place_games import PlaceGame, games_in, measured, with_sizes
from ..input.input_mode import focus_shown, mode as input_mode
from ..interface.storage import Job, StorageService
from ..theme import (
    DELETE_BUTTON_CONFIRM, DELETE_BUTTON_RED, SECONDARY_BTN_STYLE, TEXT, TEXT_INCOMPATIBLE, TEXT_SECONDARY, set_style,
)
from .block_scrollbar import BlockScrollBar
from .info_table import CORNER_RADIUS, FONT_PX, NORMAL, RowHover

ROW_HEIGHT = 20
SIZE_WIDTH = 66
DELETE_WIDTH = 68
_DIM = "#5a5a5a"  # Delete while it can't be pressed
_SELECTED = "rgb(62, 62, 62)"  # As the storage panel's, focused


class _DeleteDelegate(QStyledItemDelegate):
    """The Delete column: words on a quiet row, a button on the hovered or selected one, a brighter one to confirm."""

    def paint(self, painter, option, index):
        table = self.parent()
        row = index.row()
        text = index.data() or ""
        on = (row == table.currentRow() and table.lit) or (row == table._hover_row and not focus_shown())
        if on:
            painter.fillRect(option.rect, QColor(62, 62, 62))
        enabled = row not in table.disabled
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        fill = DELETE_BUTTON_CONFIRM if row == table.confirming else DELETE_BUTTON_RED if on else None
        if fill and enabled:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(fill))
            painter.drawRoundedRect(QRectF(option.rect).adjusted(4, 2, -4, -2), 3, 3)
        painter.setPen(QColor(_DIM if not enabled else TEXT if fill else TEXT_SECONDARY))
        font = painter.font()
        font.setPixelSize(FONT_PX)
        painter.setFont(font)
        painter.drawText(option.rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()


class _GamesTable(RowHover, QTableWidget):
    NAME, SIZE, DELETE = range(3)

    def __init__(self, parent=None):
        super().__init__(0, 3, parent)
        self.lit = False  # The controller is in it
        self.confirming = -1  # The row whose Delete reads Confirm
        self.disabled: set[int] = set()  # Rows whose Delete can't be pressed
        self.setup_hover()
        self.setItemDelegateForColumn(self.DELETE, _DeleteDelegate(self))
        header = self.horizontalHeader()
        header.setVisible(False)
        header.setMinimumSectionSize(0)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(self.NAME, QHeaderView.ResizeMode.Stretch)
        self.setColumnWidth(self.SIZE, SIZE_WIDTH)
        self.setColumnWidth(self.DELETE, DELETE_WIDTH)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setMinimumSectionSize(0)
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        self.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setVerticalScrollBar(BlockScrollBar())
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self.apply_style()

    def apply_style(self):
        set_style(self, f"""
            QTableWidget, QTableWidget > QWidget {{ background-color: {NORMAL[1]}; }}
            QTableWidget {{ border: none; }}
            QTableWidget::item {{ padding: 0px; margin: 0px; }}
            QTableWidget::item:selected {{ background-color: {_SELECTED if self.lit else NORMAL[1]}; }}
        """)


class PlaceGamesList(QWidget):
    """See the module docstring. set_service() before use; show_place() with a row's location (None: closed)."""

    close_requested = pyqtSignal()  # ✕ pressed
    _measured = pyqtSignal(object, dict)  # A place's root, its games' sizes (worker thread -> main thread)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.loc: storage.Location | None = None
        self.service: StorageService | None = None
        self._entries: list[PlaceGame] = []
        self._sizes: dict[Path, int] = {}  # This machine's games', as measured
        self._asked: set[Path] = set()  # Being measured, or were
        self._current: Path | None = None  # The selected row's
        self._confirming: Path | None = None  # Its Delete was pressed once
        self._deleting: Path | None = None  # The job running is its delete
        self._running: str | None = None  # The game being played (its normalized title)
        self._message = ""  # Why the last delete failed
        self._focused = False

        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)  # Opaque: the tables are under it
        self.setObjectName("placeGames")
        self.setStyleSheet(f"#placeGames {{ background-color: {NORMAL[1]}; border-radius: {CORNER_RADIUS}px; }}"
                           f"QLabel {{ background: transparent; font-size: {FONT_PX}px; }}")
        self.title = QLabel()
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.close_btn = QPushButton("✕")
        self.close_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.close_btn.setFixedSize(20, 18)
        self.close_btn.setStyleSheet(SECONDARY_BTN_STYLE + "QPushButton { padding: 0px; }")
        self.close_btn.clicked.connect(self.close_requested)
        top = QHBoxLayout()
        top.setContentsMargins(6, 0, 0, 0)
        top.addWidget(self.title, 1)
        top.addWidget(self.close_btn)
        self.table = _GamesTable()
        self.table.cellClicked.connect(self._on_cell_clicked)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(2)
        layout.addLayout(top)
        layout.addWidget(self.table, 1)
        self._measured.connect(self._on_measured)
        input_mode.changed.connect(self._show_focus)
        self.hide()

    def set_service(self, service: StorageService):
        self.service = service
        service.started.connect(lambda *_: self._show_state())
        service.finished.connect(self._on_job_finished)

    def set_running(self, title: str | None):
        if title != self._running:
            self._running = title
            self._show_state()

    # --- what it lists ---

    def show_place(self, loc: "storage.Location | None"):
        """The games of loc, again if it is the one shown (what it has may have changed)."""
        same = loc is not None and self.loc is not None and (loc.host, loc.root) == (self.loc.host, self.loc.root)
        self.loc = loc
        if loc is None:
            self._confirming = self._current = None
            self.hide()
            return
        if not same:
            self._confirming = self._current = None
            self._message = ""
            self._asked.clear()  # (Known sizes stay shown while they are looked at again)
        entries = with_sizes(games_in(loc), self._sizes)
        if not same or entries != self._entries:
            self._fill(entries)
            if not same:
                self.table.verticalScrollBar().setValue(0)
        if not isinstance(loc, devices.RemoteLocation):
            self._measure(loc.root, [e for e in entries if e.path not in self._asked])
        self._show_state()
        self.show()
        self.raise_()

    def _measure(self, root: Path, entries: list[PlaceGame]):
        if not entries:
            return
        self._asked |= {e.path for e in entries}

        def run():
            sizes = measured(root, entries)
            try:
                self._measured.emit(root, sizes)
            except RuntimeError:  # Gone (quitting)
                pass
        threading.Thread(target=run, name="PlaceGames", daemon=True).start()

    def _on_measured(self, root: Path, sizes: dict):
        self._sizes.update(sizes)
        if self.loc is not None and self.loc.root == root and not isinstance(self.loc, devices.RemoteLocation):
            entries = with_sizes(self._entries, self._sizes)
            if entries != self._entries:
                self._fill(entries)
            self._show_state()

    def _fill(self, entries: list[PlaceGame]):
        """The rows; the selected game stays selected, wherever it goes (gone: the one that takes its place)."""
        T, table = _GamesTable, self.table
        row = self._row_of(self._current)
        self._entries = entries
        table.setRowCount(len(entries))
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        for r, entry in enumerate(entries):
            texts = (f" {entry.name}", storage.format_size(entry.size) if entry.size is not None else "...", "Delete")
            for col, text in enumerate(texts):
                item = table.item(r, col)
                if item is None:
                    item = QTableWidgetItem()
                    font = item.font()
                    font.setPixelSize(FONT_PX)
                    item.setFont(font)
                    item.setForeground(QColor(TEXT))
                    if col == T.SIZE:
                        item.setTextAlignment(right)
                    table.setItem(r, col, item)
                if item.text() != text:
                    item.setText(text)
            table.item(r, T.NAME).setToolTip(entry.name)
        if self._current is not None:
            now = self._row_of(self._current)
            self._select(now if now >= 0 else min(row, len(entries) - 1))
        if self._row_of(self._confirming) < 0:
            self._confirming = None

    def _row_of(self, path: Path | None) -> int:
        return next((r for r, e in enumerate(self._entries) if e.path == path), -1) if path is not None else -1

    def _select(self, row: int):
        self._current = self._entries[row].path if 0 <= row < len(self._entries) else None
        if self._current is None:
            self.table.clearSelection()
            self.table.setCurrentCell(-1, -1)
        else:
            self.table.selectRow(row)
            self.table.scrollToItem(self.table.item(row, 0))

    def _can_delete(self, entry: PlaceGame) -> bool:
        return (self.service is not None and self.service.job is None and self.loc is not None and self.loc.available
                and all(g.normalized_title != self._running for g in entry.games))

    def _show_state(self):
        """The title, and each row's Delete."""
        if self.loc is None:
            return
        table = self.table
        table.disabled = {r for r, e in enumerate(self._entries) if not self._can_delete(e)}
        table.confirming = self._row_of(self._confirming)
        deleting = self._row_of(self._deleting)
        for r, entry in enumerate(self._entries):
            count = len(entry.games)
            text = ("Deleting" if r == deleting else "Delete" if r != table.confirming
                    else f"Delete ×{count}" if count > 1 else "Confirm")
            item = table.item(r, _GamesTable.DELETE)
            if item.text() != text:
                item.setText(text)
        count, sizes = len(self._entries), [e.size for e in self._entries]
        total = f", {storage.format_size(sum(sizes))}" if sizes and None not in sizes else ""
        self.title.setText(f"{self.loc.name}: {self._message}" if self._message else
                           f"{self.loc.name}: {count} game{'s' * (count != 1)}{total}")
        self.title.setToolTip(self._message)
        set_style(self.title, f"color: {TEXT_INCOMPATIBLE if self._message else TEXT};")
        table.viewport().update()

    # --- Delete ---

    def _on_cell_clicked(self, row: int, col: int):
        self._select(row)
        if col == _GamesTable.DELETE:
            self._press(row)
        else:
            self.reset_confirm()

    def _press(self, row: int):
        """Delete: the first time it asks again (Confirm), the second it deletes."""
        entry = self._entries[row]
        if not self._can_delete(entry):
            return
        self._message = ""
        if self._confirming != entry.path:
            self._confirming = entry.path
            self._show_state()
            return
        self._confirming = None
        self._deleting = entry.path  # (Before the job starts: _show_state() is called then)
        if not self.service.remove(entry.games[0], self.loc, entry.path):
            self._deleting = None
        self._show_state()

    def reset_confirm(self):
        if self._confirming is not None:
            self._confirming = None
            self._show_state()

    def _on_job_finished(self, job: Job, ok: bool, message: str):
        if self._deleting is not None and not ok:
            self._message = message
        self._deleting = None
        self._sizes.clear()  # A copy may have changed: looked at again
        self._asked.clear()
        if self.loc is not None:
            self.show_place(self.loc)

    # --- controller / keyboard focus (driven by GameDetail) ---

    def is_active(self) -> bool:
        return self.loc is not None and bool(self._entries)

    def set_focused(self, focused: bool):
        if focused == self._focused:
            return
        self._focused = focused
        if focused and self._current is None:
            self._select(0)
        if not focused:
            self.reset_confirm()
        self._show_focus()

    def _show_focus(self):
        self.table.lit = self._focused and focus_shown()
        self.table.apply_style()
        self.table.viewport().update()

    def move(self, step: int):
        row = max(0, min(len(self._entries) - 1, self._row_of(self._current) + step))
        self.reset_confirm()
        self._select(row)

    def activate(self):
        row = self._row_of(self._current)
        if row >= 0:
            self._press(row)

    def handle_back(self) -> bool:
        """B: Confirm let go of. False: nothing to (back to the storage panel)."""
        if self._confirming is None:
            return False
        self.reset_confirm()
        return True
