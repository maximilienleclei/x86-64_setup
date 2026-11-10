"""Storage panel (detail page, under Previous/Next Title): where a Windows game is,
free space everywhere, install / copy / move / delete.

A table like the rank and backup tables (without a title row), one row per location (play.storage.
locations()): its colour square, name, a bar of how full its drive is (in the
square's colour), the space left, and the size of this game's copy there.
Under it, buttons acting on the selected row:
  game there:     Copy To...  Move To...  Delete (pressed twice: Confirm Delete)
  game nowhere:   Install  <Steam account>  Log In...   (games.tsv "Steam (APPID)")
Copy To... / Move To... then asks for the destination: pick a row (A/Enter or
Copy Here / Move Here); B/Escape or Cancel goes back. A running job takes the
buttons' place (progress bar with what's going on written on it, Cancel Job), then
its result does for a few seconds: the panel never grows (it fits under the series
row of a 720p window). A job keeps running when another game is shown.

Controller / keyboard (GameDetail passes them on): Up/Down move along the rows,
then down to the buttons and Cancel Job; A on a row goes to its buttons (picks it
as the destination while choosing one); B backs out (buttons -> rows, picking ->
not picking).
"""

import subprocess
import threading
from enum import Enum
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import Qt, pyqtSignal, QObject, QRectF, QTimer
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import (
    QHBoxLayout, QLabel, QProgressBar, QPushButton, QSizePolicy, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from library import Game
from play import storage
from play.config import get_install_locations
from ..interface.storage import StorageService, Job
from ..theme import (
    TEXT, TEXT_SECONDARY, TEXT_INCOMPATIBLE, STORAGE_COLORS,
    SECONDARY_BTN_STYLE, SECONDARY_BTN_STYLE_FOCUSED,
)
from .info_table import InfoTable, NORMAL, LIT, CORNER_RADIUS, _STYLE as _TABLE_STYLE

SPACING = 6        # Between the table, the buttons and the job line (= BUTTON_SPACING)
ROW_HEIGHT = 20  # 8 locations + the button row fit under the series row at 720p
MESSAGE_MS = 4000  # A finished job's result shows in the button row this long
BAR_HEIGHT = 6

# Selected row: like the sidebar's selection, lighter while the panel has the focus
_SELECTED = "rgba(64, 64, 64, 220)"
_SELECTED_LIT = "rgba(88, 88, 88, 235)"

_DANGER_STYLE = """
    QPushButton {
        background-color: #8b0000; color: white; border: none; border-radius: 4px;
        padding: 6px 12px; font-size: 11px;
    }
"""

_JOB_BAR_STYLE = f"""
    QProgressBar {{
        background-color: rgba(45, 45, 45, 0.8); border: none; border-radius: 4px;
        color: {TEXT}; font-size: 11px; text-align: center;
    }}
    QProgressBar::chunk {{ background-color: #1e64b4; border-radius: 4px; }}
"""

_MESSAGE_STYLE = """
    QLabel {{
        background-color: rgba(45, 45, 45, 0.8); border-radius: 4px;
        color: {color}; padding: 0px 8px;
    }}
"""


class _SizeBridge(QObject):
    """Measured copy sizes, from worker threads to the main thread. Lives forever,
    so a thread finishing after its panel is gone emits into nothing."""

    ready = pyqtSignal()


_size_bridge: "_SizeBridge | None" = None


def _bridge() -> _SizeBridge:
    global _size_bridge
    if _size_bridge is None or sip.isdeleted(_size_bridge):  # (Gone with a QApplication: tests)
        _size_bridge = _SizeBridge()
    return _size_bridge


class SpaceBar(QWidget):
    """How full a drive is, in its storage colour (empty: unplugged)."""

    def __init__(self, color: str, parent=None):
        super().__init__(parent)
        self._color = QColor(color or TEXT_SECONDARY)
        self._fraction: float | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)  # Clicks select the row

    def set_fraction(self, fraction: float | None):
        self._fraction = fraction
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            rect = QRectF(4, (self.height() - BAR_HEIGHT) / 2, self.width() - 8, BAR_HEIGHT)
            p.setBrush(QColor(255, 255, 255, 30))
            p.drawRoundedRect(rect, 3, 3)
            if self._fraction is not None:
                p.setBrush(self._color)
                rect.setWidth(max(BAR_HEIGHT, rect.width() * self._fraction))
                p.drawRoundedRect(rect, 3, 3)


class _Square(QWidget):
    """A location's colour square (a widget: selection doesn't recolour it)."""

    SIZE = 8

    def __init__(self, color: str, parent=None):
        super().__init__(parent)
        self._color = QColor(color) if color else QColor(0, 0, 0, 0)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        with QPainter(self) as p:
            x, y = (self.width() - self.SIZE) // 2, (self.height() - self.SIZE) // 2
            p.fillRect(x, y, self.SIZE, self.SIZE, self._color)


class StorageTable(InfoTable):
    """The locations. Selection follows the panel's selected row."""

    COLUMNS = ["", "Location", "Space", "Free", "Game"]  # Header hidden

    def __init__(self, width: int, parent=None):
        fixed = [16, 0, 60, 62, 62]
        fixed[1] = width - sum(fixed)
        super().__init__(self.COLUMNS, fixed, parent)
        self.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        self.verticalHeader().setMinimumSectionSize(ROW_HEIGHT)
        self.setAlternatingRowColors(False)
        self._MIN_ROWS = 4
        self.horizontalHeader().hide()  # No title row: the columns speak for themselves
        self._update_height()

    def _update_height(self):
        """Up to all rows tall (no header), scrolling below that."""
        rows = self.rowCount()
        if rows == 0:
            self.setFixedHeight(0)
            return
        self.setMaximumHeight(ROW_HEIGHT * rows)
        self.setMinimumHeight(ROW_HEIGHT * min(rows, self._MIN_ROWS))
        self._update_width()
        self.verticalScrollBar().setValue(0)

    def _apply_style(self):
        header, alternate, base, handle = LIT if self.lit else NORMAL
        selected = _SELECTED_LIT if self.lit else _SELECTED
        self.setStyleSheet(_TABLE_STYLE.format(
            header=header, alternate=alternate, base=base, handle=handle, radius=CORNER_RADIUS,
        ) + f"QTableWidget::item:selected {{ background-color: {selected}; }}")

    def _update_width(self):
        """Never wider than the button rows: while it scrolls, the Location column
        makes room for the scrollbar."""
        needs_scroll = self.height() < self.maximumHeight()
        location = self._widths[1] - (self.scrollbar_width() if needs_scroll else 0)
        if self.columnWidth(1) != location:
            self.setColumnWidth(1, location)
        if self.width() != self._base_width:
            self.setFixedWidth(self._base_width)


class _Nav(Enum):
    ROWS = 0
    ACTIONS = 1
    JOB = 2


class StoragePanel(QWidget):
    """See the module docstring. set_service() before use; set_game() per page."""

    def __init__(self, width: int, parent=None):
        super().__init__(parent)
        self.game: Game | None = None
        self.service: StorageService | None = None
        self._locations = storage.locations()
        self._copies: dict[int, Path] = {}  # Row -> this game's folder there
        self._accounts = storage.steam_accounts()
        self._account = 0
        self._pick: tuple[str, Path] | None = None  # ("copy"/"move", source): choosing a destination
        self._confirm_delete: QPushButton | None = None
        self._buttons: list[QPushButton] = []
        self._nav = _Nav.ROWS
        self._button_index = 0
        self._focused = False
        self._message: tuple[str, bool] | None = None  # Last job's result for this game (text, ok)
        self._sizes: dict[Path, int] = {}
        self._width = width

        self.setFixedWidth(width)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING)

        self.table = StorageTable(width)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.cellClicked.connect(self._on_cell_clicked)
        layout.addWidget(self.table, 1)

        # One row under the table: the buttons, or (instead of them) the running
        # job / a finished job's result, so the panel never grows
        self._actions_widget = QWidget()
        self._actions_box = QHBoxLayout(self._actions_widget)
        self._actions_box.setContentsMargins(0, 0, 0, 0)
        self._actions_box.setSpacing(SPACING)
        layout.addWidget(self._actions_widget)

        self._job_box = QWidget()
        job_row = QHBoxLayout(self._job_box)
        job_row.setContentsMargins(0, 0, 0, 0)
        job_row.setSpacing(SPACING)
        self.job_bar = QProgressBar()  # Progress, with what's going on written on it
        self.job_bar.setStyleSheet(_JOB_BAR_STYLE)
        self.job_bar.setTextVisible(True)
        job_row.addWidget(self.job_bar, 1)
        self.job_label = QLabel()  # A finished job's result
        self.job_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        job_row.addWidget(self.job_label, 1)
        self.cancel_job_btn = QPushButton("Cancel Job")
        self.cancel_job_btn.setStyleSheet(SECONDARY_BTN_STYLE)
        self.cancel_job_btn.clicked.connect(self._cancel_job)
        job_row.addWidget(self.cancel_job_btn)
        layout.addWidget(self._job_box)
        self._job_box.hide()
        self.cancel_job_btn.ensurePolished()
        row_height = self.cancel_job_btn.sizeHint().height()
        for widget in (self._actions_widget, self._job_box):
            widget.setFixedHeight(row_height)

        self._message_timer = QTimer(self)
        self._message_timer.setSingleShot(True)
        self._message_timer.setInterval(MESSAGE_MS)
        self._message_timer.timeout.connect(self._clear_message)

        _bridge().ready.connect(self._update_sizes)
        self._scroll_timer = QTimer(self)  # Owned: never fires after the panel is gone
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.setInterval(0)
        self._scroll_timer.timeout.connect(self._scroll_to_selected)
        self._build_rows()

    # --- setup ---

    def set_service(self, service: StorageService):
        self.service = service
        service.started.connect(self._on_job_started)
        service.progress.connect(self._on_job_progress)
        service.finished.connect(self._on_job_finished)

    def set_header_height(self, height: int):
        """Like the other tables (GameDetail), but this one has no title row."""

    def _build_rows(self):
        self.table.setRowCount(len(self._locations))
        self._bars: list[SpaceBar] = []
        for row, loc in enumerate(self._locations):
            color = STORAGE_COLORS.get(loc.storage, "")
            self.table.setItem(row, 0, QTableWidgetItem())
            self.table.setCellWidget(row, 0, _Square(color))
            self.table.setItem(row, 1, QTableWidgetItem(loc.name))
            bar = SpaceBar(color)
            self.table.setCellWidget(row, 2, bar)
            self._bars.append(bar)
            for col in (3, 4):
                item = QTableWidgetItem()
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row, col, item)
        self.table._update_height()

    def reload_locations(self):
        """Drives plugged in / out, folders made: list the locations again."""
        locations = storage.locations()
        if locations != self._locations:
            self._locations = locations
            self._build_rows()
        self.refresh()

    # --- state ---

    def set_game(self, game: Game | None):
        self.game = game
        self._pick = None
        self._message = None
        self._message_timer.stop()
        self._nav = _Nav.ROWS
        self.refresh()
        # Start on a row holding the game (else the first plugged-in one)
        rows = list(self._copies) or [i for i, loc in enumerate(self._locations) if loc.available] or [0]
        self._select(rows[0])
        self.table.verticalScrollBar().setValue(0)

    def _installable(self) -> bool:
        return bool(self.game and self.game.steam_app_id is not None and self.game.system == "Windows")

    def selected_row(self) -> int:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return rows[0].row() if rows else 0

    def _select(self, row: int):
        if 0 <= row < self.table.rowCount():
            self.table.selectRow(row)
            self.table.scrollToItem(self.table.item(row, 0))
            # Again once the layout has settled (the table may just have been resized)
            self._scroll_timer.start()

    def _scroll_to_selected(self):
        self.table.scrollToItem(self.table.item(self.selected_row(), 0))

    def refresh(self):
        """Where the game is, the drives' space, the buttons."""
        if self.game is None:
            return
        copies = [Path(p) for _, p in get_install_locations(self.game.normalized_title)]
        self._copies = {}
        for row, loc in enumerate(self._locations):
            copy = next((c for c in copies if c.parent == loc.path), None)
            if copy is not None:
                self._copies[row] = copy
            space = storage.space(loc)
            free = self.table.item(row, 3)
            if space is None:
                self._bars[row].set_fraction(None)
                free.setText("unplugged")
                free.setForeground(QColor(TEXT_SECONDARY))
            else:
                self._bars[row].set_fraction(space.used / space.total if space.total else None)
                free.setText(storage.format_size(space.free))
                free.setForeground(QColor(TEXT))
            name = self.table.item(row, 1)
            name.setForeground(QColor(TEXT if loc.available else TEXT_SECONDARY))
            size = self.table.item(row, 4)
            size.setText(self._size_text(copy) if copy is not None else "")
        self._measure([c for c in self._copies.values() if c not in self._sizes])
        self._rebuild_actions()
        self._show_job()

    def _size_text(self, copy: Path) -> str:
        size = self._sizes.get(copy)
        return storage.format_size(size) if size is not None else "..."

    def _measure(self, paths: list[Path]):
        """Size of each copy, measured off the main thread (HDDs are slow)."""
        if not paths:
            return

        def measure():
            for path in paths:
                self._sizes[path] = storage.folder_size(path)
            _bridge().ready.emit()
        threading.Thread(target=measure, daemon=True).start()

    def _update_sizes(self):
        for row, copy in self._copies.items():
            self.table.item(row, 4).setText(self._size_text(copy))

    # --- buttons for the selected row ---

    def _rebuild_actions(self):
        busy = self.service is not None and self.service.job is not None
        row = self.selected_row()
        loc = self._locations[row] if row < len(self._locations) else None
        copy = self._copies.get(row)
        specs: list[tuple[str, callable, bool]] = []
        if self._pick:
            op, src = self._pick
            valid = loc is not None and loc.available and copy is None
            specs = [("Copy Here" if op == "copy" else "Move Here", self._run_pick, valid),
                     ("Cancel", self._end_pick, True)]
        elif self._installable() and not self._copies:
            account = self._accounts[self._account] if self._accounts else "no account"
            specs = [("Install", self._install, bool(loc and loc.available and self._accounts)),
                     (account, self._next_account, len(self._accounts) > 1),
                     ("Log In...", self._log_in, bool(self._accounts))]
        else:
            # Always there (greyed out on rows without the game), so nothing jumps
            there = copy is not None
            specs = [("Copy To...", lambda: self._start_pick("copy"), there),
                     ("Move To...", lambda: self._start_pick("move"), there),
                     ("Delete", self._delete, there)]

        for btn in self._buttons:
            self._actions_box.removeWidget(btn)
            btn.hide()
            btn.deleteLater()
        self._confirm_delete = None
        self._buttons = []
        width = (self._width - (len(specs) - 1) * SPACING) // len(specs) if specs else 0
        for i, (text, slot, enabled) in enumerate(specs):
            btn = QPushButton(text)
            btn.clicked.connect(lambda _=False, s=slot: s())
            btn.setEnabled(enabled and not busy)
            # Equal widths filling the table's width (the last takes what's left)
            last = i == len(specs) - 1
            btn.setFixedWidth(self._width - (len(specs) - 1) * (width + SPACING) if last else width)
            self._actions_box.addWidget(btn)
            self._buttons.append(btn)
        if self._nav == _Nav.ACTIONS and not self._enabled_buttons():
            self._nav = _Nav.ROWS
        self._button_index = min(self._button_index, max(0, len(self._enabled_buttons()) - 1))
        self._update_highlight()

    def _enabled_buttons(self) -> list[QPushButton]:
        return [b for b in self._buttons if b.isEnabled()]

    def _on_selection_changed(self):
        self._rebuild_actions()

    def _on_cell_clicked(self, row: int, _col: int):
        self._select(row)

    # --- actions ---

    def _next_account(self):
        if self._accounts:
            self._account = (self._account + 1) % len(self._accounts)
            self._rebuild_actions()

    def _log_in(self):
        if not self._accounts:
            return
        try:
            subprocess.Popen(storage.login_command(self._accounts[self._account]), start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            self._message = (f"Couldn't open a terminal: {e}", False)
            self._show_job()

    def _install(self):
        row = self.selected_row()
        if self.service and self._accounts:
            self.service.install(self.game, self._locations[row], self._accounts[self._account])

    def _start_pick(self, op: str):
        self._pick = (op, self._copies[self.selected_row()])
        self._nav = _Nav.ROWS
        # Start on the first place it could go
        for row, loc in enumerate(self._locations):
            if loc.available and row not in self._copies:
                self._select(row)
                break
        self._rebuild_actions()

    def _end_pick(self):
        """Back to the Copy To... / Move To... that started picking."""
        op, src = self._pick
        self._pick = None
        row = next((r for r, c in self._copies.items() if c == src), 0)
        self._select(row)
        self._rebuild_actions()
        self._nav = _Nav.ACTIONS
        self._button_index = 0 if op == "copy" else 1
        self._update_highlight()

    def _run_pick(self):
        row = self.selected_row()
        loc = self._locations[row]
        if not self._pick or not loc.available or row in self._copies or self.service is None:
            return
        op, src = self._pick
        self._pick = None
        self._nav = _Nav.ROWS
        (self.service.copy if op == "copy" else self.service.move)(self.game, src, loc)

    def _delete(self):
        btn = next((b for b in self._buttons if b.text() in ("Delete", "Confirm Delete")), None)
        if btn is None:
            return
        if self._confirm_delete is not btn:
            self._confirm_delete = btn  # First press: ask again
            btn.setText("Confirm Delete")
            self._update_highlight()
            return
        self._confirm_delete = None
        if self.service:
            self.service.delete(self.game, self._copies[self.selected_row()])

    def _reset_confirm(self):
        if self._confirm_delete is not None:
            self._confirm_delete.setText("Delete")
            self._confirm_delete = None
            self._update_highlight()

    def _cancel_job(self):
        if self.service:
            self.service.cancel()

    # --- job line ---

    def _show_job(self):
        """The running job (or for MESSAGE_MS, the last one's result) takes the
        button row's place."""
        job = self.service.job if self.service else None
        running = job is not None
        if running:
            other = self.game is None or job.game.normalized_title != self.game.normalized_title
            text = f"{job.game.name}: {job.description}" if other else job.description
            if job.fraction is not None:
                text += f" ({int(job.fraction * 100)}%)"
            self.job_bar.setToolTip(f"{text}\n{job.text}" if job.text else text)  # Sizes, speed
            if job.fraction is None:
                self.job_bar.setRange(0, 0)  # Busy
            else:
                self.job_bar.setRange(0, 1000)
                self.job_bar.setValue(int(job.fraction * 1000))
            # Elided to the bar (QProgressBar would clip it)
            self.cancel_job_btn.ensurePolished()
            width = self._width - self.cancel_job_btn.sizeHint().width() - SPACING - 16
            self.job_bar.setFormat(self.job_bar.fontMetrics().elidedText(
                text, Qt.TextElideMode.ElideRight, width))  # (Only %p/%v/%m are placeholders)
        elif self._message:
            text, ok = self._message
            self.job_label.setStyleSheet(_MESSAGE_STYLE.format(color=TEXT if ok else TEXT_INCOMPATIBLE))
            self.job_label.setText(self.job_label.fontMetrics().elidedText(
                text, Qt.TextElideMode.ElideRight, self._width - 16))
        self.job_bar.setVisible(running)
        self.cancel_job_btn.setVisible(running)
        self.job_label.setVisible(not running and self._message is not None)
        showing = running or self._message is not None
        self._job_box.setVisible(showing)
        self._actions_widget.setVisible(not showing)
        if self._nav == _Nav.JOB and not running:
            self._nav = _Nav.ROWS
        if self._nav == _Nav.ACTIONS and showing:
            self._nav = _Nav.ROWS
        self._update_highlight()

    def _clear_message(self):
        self._message = None
        self._show_job()

    def _on_job_started(self, job: Job):
        self._message = None
        self.refresh()
        if self._focused:
            self._nav = _Nav.JOB  # Everything else waits for it
            self._update_highlight()

    def _on_job_progress(self, job: Job):
        self._show_job()

    def _on_job_finished(self, job: Job, ok: bool, message: str):
        for path in list(self._sizes):  # Copies changed: measure again
            del self._sizes[path]
        if self.game and job.game.normalized_title == self.game.normalized_title:
            self._message = (message, ok)
            self._message_timer.start()
        self.reload_locations()  # A Windows folder may have been made
        if self._nav == _Nav.JOB:
            self._nav = _Nav.ROWS
            self._update_highlight()

    # --- controller / keyboard focus (driven by GameDetail) ---

    def is_active(self) -> bool:
        return self.isVisible() and self.game is not None

    def set_focused(self, focused: bool):
        self._focused = focused
        if not focused:
            self._reset_confirm()
            self._nav = _Nav.ROWS
        self.table.set_focused(focused and self._nav == _Nav.ROWS)
        self._update_highlight()

    def _update_highlight(self):
        enabled = self._enabled_buttons()
        focused_btn = None
        if self._focused and self._nav == _Nav.ACTIONS and enabled:
            focused_btn = enabled[min(self._button_index, len(enabled) - 1)]
        elif self._focused and self._nav == _Nav.JOB:
            focused_btn = self.cancel_job_btn
        for btn in self._buttons + [self.cancel_job_btn]:
            if btn is self._confirm_delete:
                btn.setStyleSheet(_DANGER_STYLE)
            else:
                btn.setStyleSheet(SECONDARY_BTN_STYLE_FOCUSED if btn is focused_btn else SECONDARY_BTN_STYLE)
        self.table.set_focused(self._focused and self._nav == _Nav.ROWS)

    def _set_nav(self, nav: _Nav, index: int = 0):
        if self._nav == _Nav.ACTIONS and (nav != _Nav.ACTIONS or index != self._button_index):
            self._reset_confirm()
        self._nav = nav
        self._button_index = index
        self._update_highlight()

    def _job_focusable(self) -> bool:
        return not self.cancel_job_btn.isHidden() and not self._job_box.isHidden()

    def nav_up(self) -> bool:
        """False: at the top (leave the panel upwards)."""
        if self._nav == _Nav.JOB:
            self._set_nav(_Nav.ACTIONS if self._enabled_buttons() else _Nav.ROWS, self._button_index)
            return True
        if self._nav == _Nav.ACTIONS:
            self._set_nav(_Nav.ROWS)
            return True
        row = self.selected_row()
        if row == 0:
            return False
        self._select(row - 1)
        return True

    def nav_down(self) -> bool:
        if self._nav == _Nav.ROWS:
            row = self.selected_row()
            if row < self.table.rowCount() - 1:
                self._select(row + 1)
            elif self._enabled_buttons():
                self._set_nav(_Nav.ACTIONS)
            elif self._job_focusable():
                self._set_nav(_Nav.JOB)
            return True
        if self._nav == _Nav.ACTIONS and self._job_focusable():
            self._set_nav(_Nav.JOB)
        return True

    def nav_left(self) -> bool:
        """False: leave the panel (to the game list)."""
        if self._nav == _Nav.ACTIONS and self._button_index > 0:
            self._set_nav(_Nav.ACTIONS, self._button_index - 1)
            return True
        return False

    def nav_right(self) -> bool:
        """False: leave the panel (to the tables)."""
        if self._nav == _Nav.ACTIONS and self._button_index < len(self._enabled_buttons()) - 1:
            self._set_nav(_Nav.ACTIONS, self._button_index + 1)
            return True
        return False

    def activate(self):
        if self._nav == _Nav.ROWS:
            if self._pick:
                self._run_pick()  # This row is the destination
            elif self._enabled_buttons():
                self._set_nav(_Nav.ACTIONS)
            return
        if self._nav == _Nav.ACTIONS:
            enabled = self._enabled_buttons()
            if enabled:
                enabled[min(self._button_index, len(enabled) - 1)].click()
            return
        if self._nav == _Nav.JOB:
            self._cancel_job()

    def back(self) -> bool:
        """B / Escape. False: nothing to back out of here."""
        if self._pick:
            self._end_pick()
            return True
        if self._nav != _Nav.ROWS:
            self._set_nav(_Nav.ROWS)
            return True
        return False
