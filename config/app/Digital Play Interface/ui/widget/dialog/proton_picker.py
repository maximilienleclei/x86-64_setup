"""Which Proton build a game plays with: a short list, opened by the Proton button under Play (play/proton.py)."""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout

from library import Game
from play.proton import Choice, label
from ...input.gamepad import GamepadAction
from ...theme import BACKGROUND, BACKGROUND_HOVER, BACKGROUND_LIGHT, BORDER, TEXT, TEXT_SECONDARY


class ProtonPickerDialog(QDialog):
    """One row per choice, the one in use marked; a press takes it and closes the list.
    Controller/keyboard (NavigationManager): Up/Down, A takes the row, B closes."""

    chosen = pyqtSignal(object)  # The build to play with (None: always the newest)

    def __init__(self, game: Game, choice: Choice, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setMinimumWidth(420)
        self.setStyleSheet(f"""
            QDialog {{ background-color: {BACKGROUND}; border: 1px solid {BORDER}; }}
            QLabel {{ color: {TEXT}; }}
            QPushButton {{
                background-color: {BACKGROUND_LIGHT}; color: {TEXT}; border: none; border-radius: 4px;
                padding: 10px 12px; text-align: left;
            }}
            QPushButton:hover, QPushButton[navFocus="true"] {{ background-color: {BACKGROUND_HOVER}; }}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)
        title = QLabel(game.name)
        title.setStyleSheet("font-size: 15px; font-weight: bold;")
        title.setWordWrap(True)
        layout.addWidget(title)
        if choice.failed:
            hint = QLabel(f"It closed right after starting with {label(choice.used)}.")
            hint.setStyleSheet(f"color: {TEXT_SECONDARY};")
            layout.addWidget(hint)

        self.rows: list[QPushButton] = []
        self._add_row("Newest", choice.newest, None, not choice.put_back)
        if choice.previous:
            self._add_row("Last that worked here", choice.previous, choice.previous, choice.used == choice.previous)
        for row in self.rows:
            layout.addWidget(row)
        self._index = next((i for i, row in enumerate(self.rows) if row.property("inUse")), 0)
        if choice.failed and not choice.put_back and len(self.rows) > 1:
            self._index = 1  # What to try next
        self._show_focus()

    def _add_row(self, name: str, build: str, value: str | None, in_use: bool):
        row = QPushButton(f"{'●' if in_use else '○'}  {name}:  {label(build)}")
        row.setProperty("inUse", in_use)
        row.setAutoDefault(False)
        row.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # The focus is handle_nav_action's
        row.clicked.connect(lambda: self._take(value))
        self.rows.append(row)

    def _take(self, value: str | None):
        self.chosen.emit(value)
        self.accept()

    def _show_focus(self):
        for i, row in enumerate(self.rows):
            row.setProperty("navFocus", i == self._index)
            row.style().unpolish(row)
            row.style().polish(row)

    def handle_nav_action(self, action: GamepadAction):
        """Called by NavigationManager for d-pad/arrows, A/Enter, B/Escape."""
        if action in (GamepadAction.UP, GamepadAction.DOWN):
            step = -1 if action == GamepadAction.UP else 1
            self._index = max(0, min(len(self.rows) - 1, self._index + step))
            self._show_focus()
        elif action == GamepadAction.SELECT:
            self.rows[self._index].click()
        elif action == GamepadAction.BACK:
            self.reject()
