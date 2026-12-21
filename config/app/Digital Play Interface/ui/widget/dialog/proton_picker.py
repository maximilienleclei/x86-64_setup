"""Which Proton build a game plays with, and with which launch options of other players: a short list, opened by the Proton button under Play (play/proton.py)."""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout

from library import Game
from play.player_suggestions import Suggestion
from play.proton import Choice, find, label
from play.proton_options import known
from ...input.gamepad import GamepadAction
from ...theme import BACKGROUND, BACKGROUND_HOVER, BACKGROUND_LIGHT, BORDER, TEXT, TEXT_SECONDARY


class ProtonPickerDialog(QDialog):
    """One row per choice, the one in use marked; a press takes it and closes the list.
    Controller/keyboard (NavigationManager): Up/Down, A takes the row, B closes."""

    chosen = pyqtSignal(object, object)  # The build to play with (None: always the newest), launch options (a tuple)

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
        plain = not choice.options and choice.missing is None
        self._add_row(f"Newest:  {label(choice.newest)}", None, (), not choice.changed)
        if choice.previous:
            self._add_row(f"Last that worked here:  {label(choice.previous)}", choice.previous, (),
                          plain and choice.used == choice.previous)
        for suggestion in choice.suggested:
            self._add_suggestion(suggestion, choice.uses(suggestion))
        if choice.changed and not any(row.property("inUse") for row in self.rows):  # Suggested once, no longer
            self._add_row(f"Chosen before:  {' '.join([label(choice.missing or choice.used), *choice.options])}",
                          None if choice.used == choice.newest and not choice.missing else choice.missing or choice.used,
                          choice.options, True)
        for row in self.rows:
            layout.addWidget(row)
        if choice.suggested:
            credit = QLabel("Players' suggestions: ProtonDB.com (Open Database License)")
            credit.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10px;")
            layout.addWidget(credit)
        self._index = next((i for i, row in enumerate(self.rows) if row.property("inUse")), 0)
        if choice.failed and not choice.changed and len(self.rows) > 1:
            self._index = 1  # What to try next
        self._show_focus()

    def _add_row(self, text: str, build: str | None, options: tuple[str, ...], in_use: bool):
        row = QPushButton(f"{'●' if in_use else '○'}  {text}")
        row.setProperty("inUse", in_use)
        row.setAutoDefault(False)
        row.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # The focus is handle_nav_action's
        row.clicked.connect(lambda: self._take(build, options))
        self.rows.append(row)

    def _add_suggestion(self, suggestion: Suggestion, in_use: bool):
        """What it does, how many players say so; under it, the options as they are written."""
        if suggestion.build:
            what = label(suggestion.build)
            more = "installed" if find(suggestion.build) else "downloaded first, 600 MB or more"
        else:
            what, more = ", ".join(known(o) or "" for o in suggestion.options), "  ".join(suggestion.options)
        self._add_row(f"Suggested by {suggestion.players} of {suggestion.of} players:  {what}\n     {more}",
                      suggestion.build, suggestion.options, in_use)

    def _take(self, build: str | None, options: tuple[str, ...]):
        self.chosen.emit(build, options)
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
