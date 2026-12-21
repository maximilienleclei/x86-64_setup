"""Which Proton build a game plays with, and with which launch options of other players: two short lists, opened by the Proton button under Play (play/proton.py)."""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout

from library import Game
from play.proton import Choice, find, label
from play.proton_options import clash, known
from ...input.gamepad import GamepadAction
from ...theme import BACKGROUND, BACKGROUND_HOVER, BACKGROUND_LIGHT, BORDER, TEXT, TEXT_SECONDARY


def _release(build: str) -> str:
    return build.removesuffix("-x86_64")


class ProtonPickerDialog(QDialog):
    """The versions, one picked; the options, any ticked; Done keeps them.
    Controller/keyboard (NavigationManager): Up/Down, A presses the row, B closes and changes nothing."""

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

        self.rows: list[QPushButton] = []  # Every one the controller stops at: versions, options, Done
        self._versions: dict[QPushButton, str | None] = {}  # Row -> its build (None: always the newest)
        self._options: dict[QPushButton, str] = {}          # Row -> its launch option
        self._build = self._was_build = None if choice.used == choice.newest and not choice.missing \
            else _release(choice.missing or choice.used)
        self._ticked = [*choice.options]
        self._was_ticked = choice.options

        self._add_heading("Proton version (pick one)")
        for build, text in self._version_texts(choice).items():
            self._versions[self._add_row(text, lambda _, build=build: self._pick(build))] = build
        players = {s.options[0]: f"{s.players} of {s.of} players" for s in choice.suggested if s.options}
        options = list(dict.fromkeys([*players, *choice.options]))  # (One chosen before may be suggested no longer)
        if options:
            self._add_heading("Options from other players (pick any)")
        for option in options:
            what = known(option) or option
            text = f"{what[0].upper()}{what[1:]}\n      {players.get(option, 'chosen before')}:  {option}"
            self._options[self._add_row(text, lambda _, option=option: self._tick(option))] = option
        if choice.suggested:
            credit = QLabel("Players' suggestions: ProtonDB.com (Open Database License)")
            credit.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10px;")
            layout.addWidget(credit)
        self.done_btn = self._add_row("Done", self._done)
        self.done_btn.setStyleSheet("text-align: center;")

        self._index = next(i for i, row in enumerate(self.rows) if self._versions.get(row) == self._build)
        if choice.failed and self._build is None and len(self._versions) + len(self._options) > 1:
            self._index = 1  # What to try next
        self._show_state()
        self._show_focus()

    @staticmethod
    def _version_texts(choice: Choice) -> dict[str | None, str]:
        """The builds to pick from, one row each."""
        texts: dict[str | None, str] = {None: f"Newest:  {label(choice.newest)}"}
        if choice.previous:
            texts[_release(choice.previous)] = f"Last that worked here:  {label(choice.previous)}"
        for suggestion in choice.suggested:
            build, players = suggestion.build, f"{suggestion.players} of {suggestion.of} players"
            if build and build in texts:
                texts[build] += f"\n      also suggested by {players}"
            elif build:
                here = "installed" if find(build) else "downloaded first, 600 MB or more"
                texts[build] = f"Suggested by {players}:  {label(build)}\n      {here}"
        chosen = choice.missing or choice.used
        if chosen != choice.newest:  # Suggested once, no longer
            texts.setdefault(_release(chosen), f"Chosen before:  {label(chosen)}")
        return texts

    def _add_heading(self, text: str):
        heading = QLabel(text)
        heading.setStyleSheet(f"color: {TEXT_SECONDARY}; padding-top: 6px;")
        self.layout().addWidget(heading)

    def _add_row(self, text: str, pressed) -> QPushButton:
        row = QPushButton(text)
        row.setProperty("says", text)
        row.setAutoDefault(False)
        row.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # The focus is handle_nav_action's
        row.clicked.connect(pressed)
        self.rows.append(row)
        self.layout().addWidget(row)
        return row

    def _pick(self, build: str | None):
        self._build = build
        self._show_state()

    def _tick(self, option: str):
        """On or off; on, those it can't go with are off."""
        if option in self._ticked:
            self._ticked.remove(option)
        else:
            self._ticked = [o for o in self._ticked if not clash(o, option)] + [option]
        self._show_state()

    def _done(self):
        if self._build != self._was_build or set(self._ticked) != set(self._was_ticked):
            self.chosen.emit(self._build, tuple(self._ticked))
        self.accept()

    def _show_state(self):
        for row, build in self._versions.items():
            row.setText(f"{'●' if build == self._build else '○'}  {row.property('says')}")
        for row, option in self._options.items():
            row.setText(f"{'☑' if option in self._ticked else '☐'}  {row.property('says')}")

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
