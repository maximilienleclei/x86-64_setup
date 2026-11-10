"""Storage dialog: where a Windows game is, free space everywhere, install/copy/move/delete.

One row per location (play.storage.locations()): its colour square, name, how
full its drive is, and whether this game is there. Buttons on a row:
  game there:     Copy To...  Move To...  Delete (pressed twice: Confirm Delete)
  game not there: Install (games.tsv "Steam (APPID)" games, with steamcmd)
Copy To... / Move To... then asks for the destination: the other rows get
Copy Here / Move Here (B/Escape or Cancel goes back).

Controller / keyboard (via handle_nav_action): Up/Down between rows of buttons,
Left/Right along a row, A/Enter presses, B/Escape backs out / closes.
A job keeps running when the dialog is closed (StorageService).
"""

import subprocess
import threading
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal, QRectF
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QWidget, QProgressBar,
)

from library import Game
from play import storage
from play.config import get_install_locations
from ...input.gamepad import GamepadAction
from ...interface.storage import StorageService, Job
from ...theme import (
    BACKGROUND, BACKGROUND_LIGHT, TEXT, TEXT_SECONDARY, TEXT_INCOMPATIBLE, BORDER, STORAGE_COLORS,
)

BAR_WIDTH = 140
ROW_HEIGHT = 32
FULL_WARNING = 0.95  # Drive fuller than this: its bar turns red

_STYLE = f"""
    QDialog {{ background-color: {BACKGROUND}; border: 1px solid {BORDER}; }}
    QLabel {{ color: {TEXT}; }}
    QLabel[secondary="true"] {{ color: {TEXT_SECONDARY}; }}
    QPushButton {{
        background-color: {BACKGROUND_LIGHT}; color: {TEXT};
        border: 1px solid transparent; border-radius: 4px; padding: 5px 10px;
    }}
    QPushButton:hover {{ background-color: #3d3d3d; }}
    QPushButton:disabled {{ color: #606060; }}
    QPushButton[focused="true"] {{ border: 1px solid {TEXT}; background-color: #3d3d3d; }}
    QPushButton[danger="true"] {{ background-color: #8b0000; color: white; }}
    QProgressBar {{
        background-color: {BACKGROUND_LIGHT}; border: none; border-radius: 3px;
        height: 8px; text-align: center; color: transparent;
    }}
    QProgressBar::chunk {{ background-color: #1e64b4; border-radius: 3px; }}
"""


class _Square(QWidget):
    def __init__(self, color: str, parent=None):
        super().__init__(parent)
        self._color = QColor(color) if color else QColor(0, 0, 0, 0)
        self.setFixedSize(10, 10)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.fillRect(self.rect(), self._color)


class SpaceBar(QWidget):
    """How full a drive is (empty frame: unplugged)."""

    def __init__(self, color: str, parent=None):
        super().__init__(parent)
        self._color = QColor(color or TEXT_SECONDARY)
        self._fraction: float | None = None
        self.setFixedSize(BAR_WIDTH, 8)

    def set_fraction(self, fraction: float | None):
        self._fraction = fraction
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(BACKGROUND_LIGHT))
            p.drawRoundedRect(QRectF(self.rect()), 3, 3)
            if self._fraction is not None:
                color = QColor(TEXT_INCOMPATIBLE) if self._fraction > FULL_WARNING else self._color
                p.setBrush(color)
                p.drawRoundedRect(QRectF(0, 0, max(6.0, self.width() * self._fraction), self.height()), 3, 3)


class _Row:
    """A location's widgets."""

    def __init__(self, loc: storage.Location, name_width: int):
        self.loc = loc
        self.copy: Path | None = None  # This game's folder there
        self.widget = QWidget()
        self.widget.setFixedHeight(ROW_HEIGHT)  # Same with or without buttons
        layout = QHBoxLayout(self.widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        color = STORAGE_COLORS.get(loc.storage, "")
        layout.addWidget(_Square(color))
        self.name = QLabel(loc.name)
        self.name.setFixedWidth(name_width)
        layout.addWidget(self.name)
        self.bar = SpaceBar(color)
        layout.addWidget(self.bar)
        self.space = QLabel()
        self.space.setProperty("secondary", True)
        self.space.setMinimumWidth(QLabel().fontMetrics().horizontalAdvance("0000.0 GB free of 0000.0 GB"))
        layout.addWidget(self.space)
        self.status = QLabel()
        layout.addWidget(self.status, 1)
        self.buttons_box = QHBoxLayout()
        self.buttons_box.setSpacing(6)
        layout.addLayout(self.buttons_box)
        self.buttons: list[QPushButton] = []

    def set_buttons(self, buttons: list[QPushButton]):
        for btn in self.buttons:
            self.buttons_box.removeWidget(btn)
            btn.hide()
            btn.deleteLater()
        self.buttons = buttons
        for btn in buttons:
            self.buttons_box.addWidget(btn)  # Parented first: styled by the dialog
            btn.ensurePolished()
            btn.setMinimumWidth(btn.sizeHint().width())  # Never squeezed by the status text


class StorageDialog(QDialog):
    """Storage of one game (see module docstring)."""

    _sizes_ready = pyqtSignal()  # Copy sizes measured (worker thread -> here)

    def __init__(self, game: Game, service: StorageService, parent=None):
        super().__init__(parent)
        self.game = game
        self.service = service
        self._accounts = storage.steam_accounts()
        self._account = 0
        self._pick: tuple[str, Path] | None = None  # ("copy"/"move", source folder): choosing a destination
        self._confirm_delete: QPushButton | None = None
        self._focus: QPushButton | None = None
        self._sizes: dict[Path, int] = {}

        self.setWindowTitle(f"Storage: {game.name}")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setModal(True)
        self.setStyleSheet(_STYLE)
        self._build()

        service.started.connect(self._on_job_started)
        service.progress.connect(self._on_job_progress)
        service.finished.connect(self._on_job_finished)
        self._sizes_ready.connect(self._update_sizes)
        self._show_job(service.job)
        self.refresh()

    # --- layout ---

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        title = QLabel(self.game.name)
        title.setStyleSheet("font-size: 18px; font-weight: bold;")
        layout.addWidget(title)

        # Steam account (Install logs in with steamcmd's cached credentials)
        self.account_btn = QPushButton()
        self.account_btn.clicked.connect(self._next_account)
        self.login_btn = QPushButton("Log In...")
        self.login_btn.setToolTip("Opens a terminal to log in to steamcmd once (password, Steam Guard)")
        self.login_btn.clicked.connect(self._log_in)
        self._account_row = QWidget()
        account_layout = QHBoxLayout(self._account_row)
        account_layout.setContentsMargins(0, 0, 0, 0)
        label = QLabel(f"Steam app {self.game.steam_app_id}, install as:")
        label.setProperty("secondary", True)
        account_layout.addWidget(label)
        account_layout.addWidget(self.account_btn)
        account_layout.addWidget(self.login_btn)
        account_layout.addStretch()
        layout.addWidget(self._account_row)
        self._update_account()

        self.hint = QLabel()
        self.hint.setProperty("secondary", True)
        layout.addWidget(self.hint)

        locs = storage.locations()
        name_width = max(QLabel().fontMetrics().horizontalAdvance(loc.name) for loc in locs) + 4
        self.rows = [_Row(loc, name_width) for loc in locs]
        rows_box = QVBoxLayout()
        rows_box.setSpacing(4)
        for row in self.rows:
            rows_box.addWidget(row.widget)
        layout.addLayout(rows_box)

        # Job: what runs, its progress, Cancel
        self.job_label = QLabel()
        self.job_bar = QProgressBar()
        self.job_bar.setTextVisible(False)
        self.job_text = QLabel()
        self.job_text.setProperty("secondary", True)
        self.cancel_job_btn = QPushButton("Cancel Job")
        self.cancel_job_btn.clicked.connect(self.service.cancel)
        self._job_box = QWidget()
        job_layout = QVBoxLayout(self._job_box)
        job_layout.setContentsMargins(0, 6, 0, 0)
        job_row = QHBoxLayout()
        job_row.addWidget(self.job_label)
        job_row.addWidget(self.job_bar, 1)
        job_row.addWidget(self.cancel_job_btn)
        job_layout.addLayout(job_row)
        job_layout.addWidget(self.job_text)
        layout.addWidget(self._job_box)

        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.reject)
        bottom = QHBoxLayout()
        bottom.addStretch()
        bottom.addWidget(self.close_btn)
        layout.addLayout(bottom)
        self.setMinimumWidth(900)

    def _installable(self) -> bool:
        return self.game.steam_app_id is not None and self.game.system == "Windows"

    # --- state ---

    def refresh(self):
        """Re-read where the game is and the drives' space; rebuild the buttons."""
        copies = [Path(p) for _, p in get_install_locations(self.game.normalized_title)]
        busy = self.service.job is not None
        focus_at = self._position()  # Buttons are rebuilt: keep the focus where it was
        self._confirm_delete = None
        for row in self.rows:
            row.copy = next((c for c in copies if c.parent == row.loc.path), None)
        for row in self.rows:
            space = storage.space(row.loc)
            if space is None:
                row.bar.set_fraction(None)
                row.space.setText("unplugged")
            else:
                row.bar.set_fraction(space.used / space.total if space.total else None)
                row.space.setText(f"{storage.format_size(space.free)} free of {storage.format_size(space.total)}")
            row.name.setEnabled(row.loc.available)
            if row.copy is not None:
                size = self._sizes.get(row.copy)
                row.status.setText(f"Installed ({storage.format_size(size)})" if size is not None else "Installed")
            else:
                row.status.setText("")
            row.set_buttons(self._row_buttons(row, busy))
        self._measure_copies([r.copy for r in self.rows if r.copy is not None and r.copy not in self._sizes])

        if self._pick:
            verb = "copy" if self._pick[0] == "copy" else "move"
            self.hint.setText(f"Where to {verb} it? (B / Escape: back)")
        elif not any(r.copy for r in self.rows):
            self.hint.setText("Not installed in any game folder"
                              + ("; Install puts it in one" if self._installable() else ""))
        else:
            self.hint.setText("")
        self.hint.setVisible(bool(self.hint.text()))
        # The Steam account is for Install, only offered while it's nowhere
        self._account_row.setHidden(not self._installable() or any(r.copy for r in self.rows))
        for btn in (self.account_btn, self.login_btn):
            btn.setEnabled(not busy and bool(self._accounts))
        self._ensure_focus(focus_at)

    def _row_buttons(self, row: _Row, busy: bool) -> list[QPushButton]:
        def button(text, slot, enabled=True):
            btn = QPushButton(text)
            btn.clicked.connect(slot)
            btn.setEnabled(enabled and not busy)
            return btn

        available = row.loc.available
        if self._pick:
            op, src = self._pick
            if row.copy == src:
                return [button("Cancel", self._end_pick)]
            if row.copy is None and available:
                text = "Copy Here" if op == "copy" else "Move Here"
                return [button(text, lambda _, r=row: self._run_pick(r))]
            return []
        if row.copy is not None:
            return [
                button("Copy To...", lambda _, r=row: self._start_pick("copy", r.copy)),
                button("Move To...", lambda _, r=row: self._start_pick("move", r.copy)),
                button("Delete", lambda _, r=row: self._delete(r)),
            ]
        if self._installable() and not any(r.copy for r in self.rows):
            # Once it's somewhere, Copy To... puts it elsewhere (no download)
            return [button("Install", lambda _, r=row: self._install(r), available and bool(self._accounts))]
        return []

    def _measure_copies(self, paths: list[Path]):
        """Size of each copy, measured off the main thread (HDDs are slow)."""
        if not paths:
            return

        def measure():
            for path in paths:
                self._sizes[path] = storage.folder_size(path)
            try:
                self._sizes_ready.emit()
            except RuntimeError:  # Dialog gone
                pass
        threading.Thread(target=measure, daemon=True).start()

    def _update_sizes(self):
        for row in self.rows:
            if row.copy is not None and row.copy in self._sizes:
                row.status.setText(f"Installed ({storage.format_size(self._sizes[row.copy])})")

    # --- actions ---

    def _update_account(self):
        if self._accounts:
            self.account_btn.setText(self._accounts[self._account])
        else:
            self.account_btn.setText(f"(none: add one to {storage.ACCOUNTS_FILE.name})")

    def _next_account(self):
        if self._accounts:
            self._account = (self._account + 1) % len(self._accounts)
            self._update_account()

    def _log_in(self):
        if not self._accounts:
            return
        try:
            subprocess.Popen(storage.login_command(self._accounts[self._account]), start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            self.job_text.setText(f"Couldn't open a terminal: {e}")

    def _install(self, row: _Row):
        if self._accounts:
            self.service.install(self.game, row.loc, self._accounts[self._account])

    def _start_pick(self, op: str, src: Path):
        self._pick = (op, src)
        self.refresh()
        self._focus_first_row_button()

    def _end_pick(self):
        """Back to the Copy To... / Move To... that started picking."""
        op, src = self._pick
        self._pick = None
        self.refresh()
        text = "Copy To..." if op == "copy" else "Move To..."
        row = next((r for r in self.rows if r.copy == src), None)
        btn = next((b for b in row.buttons if b.text() == text), None) if row else None
        if btn is not None:
            self._set_focus(btn)

    def _run_pick(self, row: _Row):
        op, src = self._pick
        self._pick = None
        (self.service.copy if op == "copy" else self.service.move)(self.game, src, row.loc)

    def _delete(self, row: _Row):
        btn = self._focus if self._focus in row.buttons else row.buttons[-1]
        if self._confirm_delete is not btn:
            # First press: ask again
            self._reset_confirm()
            self._confirm_delete = btn
            btn.setText("Confirm Delete")
            btn.setProperty("danger", True)
            self._repolish(btn)
            return
        self._confirm_delete = None
        self.service.delete(self.game, row.copy)

    def _reset_confirm(self):
        if self._confirm_delete is not None:
            try:
                self._confirm_delete.setText("Delete")
                self._confirm_delete.setProperty("danger", False)
                self._repolish(self._confirm_delete)
            except RuntimeError:  # Rebuilt meanwhile
                pass
            self._confirm_delete = None

    # --- job display ---

    def _show_job(self, job: Job | None, message: str | None = None, ok: bool = True):
        running = job is not None and message is None
        self._job_box.setVisible(job is not None)
        self.cancel_job_btn.setEnabled(running)
        self.cancel_job_btn.setVisible(running)
        self.job_bar.setVisible(running)
        if running:
            other = "" if job.game.normalized_title == self.game.normalized_title else f"{job.game.name}: "
            self.job_label.setText(f"{other}{job.description}")
            if job.fraction is None:
                self.job_bar.setRange(0, 0)  # Busy
            else:
                self.job_bar.setRange(0, 1000)
                self.job_bar.setValue(int(job.fraction * 1000))
            self.job_text.setText(job.text)
        elif message is not None:
            same = job.game.normalized_title == self.game.normalized_title
            self.job_label.setText(message if same else f"{job.game.name}: {message}")
            self.job_label.setStyleSheet("" if ok else f"color: {TEXT_INCOMPATIBLE};")
            self.job_text.setText("")
        else:
            self.job_label.setText("")
            self.job_text.setText("")

    def _on_job_started(self, job: Job):
        self.job_label.setStyleSheet("")
        self._show_job(job)
        self.refresh()

    def _on_job_progress(self, job: Job):
        self._show_job(job)

    def _on_job_finished(self, job: Job, ok: bool, message: str):
        self._show_job(job, message, ok)
        self._sizes.clear()
        self.refresh()

    # --- controller / keyboard focus ---

    def _nav_rows(self) -> list[list[QPushButton]]:
        rows = []
        if not self._account_row.isHidden():
            rows.append([b for b in (self.account_btn, self.login_btn) if b.isEnabled()])
        rows += [[b for b in r.buttons if b.isEnabled()] for r in self.rows]
        rows.append([self.cancel_job_btn] if not self.cancel_job_btn.isHidden() and self.cancel_job_btn.isEnabled() else [])
        rows.append([self.close_btn])
        return [r for r in rows if r]

    def _position(self) -> tuple[int, int]:
        for i, row in enumerate(self._nav_rows()):
            if self._focus in row:
                return i, row.index(self._focus)
        return -1, 0

    def _set_focus(self, btn: QPushButton | None):
        old = self._focus
        if old is not None and old is not btn:
            if old is self._confirm_delete:
                self._reset_confirm()
            try:
                old.setProperty("focused", False)
                self._repolish(old)
            except RuntimeError:
                pass
        self._focus = btn
        if btn is not None:
            btn.setProperty("focused", True)
            self._repolish(btn)

    def _focus_first_row_button(self):
        rows = [[b for b in r.buttons if b.isEnabled()] for r in self.rows]
        first = next((r[0] for r in rows if r), None)
        if first is None and self.service.job is not None:
            first = self.cancel_job_btn  # Everything waits for the job
        self._set_focus(first or self.close_btn)

    def _ensure_focus(self, at: tuple[int, int] = (-1, 0)):
        """Focus on a button that's still there: the one at `at` (row, column) of
        the rebuilt rows, else the first row button."""
        if self._focus is not None and self._position()[0] >= 0:
            return
        self._focus = None
        rows = self._nav_rows()
        i, j = at
        if 0 <= i < len(rows):
            self._set_focus(rows[i][min(j, len(rows[i]) - 1)])
        else:
            self._focus_first_row_button()

    @staticmethod
    def _repolish(btn: QPushButton):
        btn.style().unpolish(btn)
        btn.style().polish(btn)

    def handle_nav_action(self, action: GamepadAction):
        rows = self._nav_rows()
        i, j = self._position()
        if action in (GamepadAction.UP, GamepadAction.DOWN) and rows:
            step = -1 if action == GamepadAction.UP else 1
            i = max(0, min(len(rows) - 1, i + step)) if i >= 0 else 0
            self._set_focus(rows[i][min(j, len(rows[i]) - 1)])
        elif action in (GamepadAction.LEFT, GamepadAction.RIGHT) and i >= 0:
            step = -1 if action == GamepadAction.LEFT else 1
            row = rows[i]
            self._set_focus(row[max(0, min(len(row) - 1, j + step))])
        elif action == GamepadAction.SELECT and self._focus is not None:
            self._focus.click()
        elif action == GamepadAction.BACK:
            if self._pick:
                self._end_pick()
            else:
                self.reject()

    def keyPressEvent(self, event):
        # Escape with a destination being picked: back to the buttons (not close)
        if event.key() == Qt.Key.Key_Escape and self._pick:
            self._end_pick()
            return
        super().keyPressEvent(event)

    def done(self, result):
        for signal, slot in ((self.service.started, self._on_job_started),
                             (self.service.progress, self._on_job_progress),
                             (self.service.finished, self._on_job_finished)):
            try:
                signal.disconnect(slot)
            except TypeError:
                pass
        super().done(result)
