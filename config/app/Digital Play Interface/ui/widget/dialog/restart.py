"""Play's question before it restarts the machine into another system (play/other_system.py)."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from ...input.gamepad import GamepadAction
from ...theme import BACKGROUND, BACKGROUND_HOVER, BACKGROUND_LIGHT, BORDER, TEXT, TEXT_SECONDARY


class RestartDialog(QDialog):
    """Restart (accepted) or Cancel. Controller/keyboard (NavigationManager): the d-pad between them, A presses,
    B cancels."""

    def __init__(self, system: str, note: str = "", parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setMinimumWidth(380)
        self.setStyleSheet(f"""
            QDialog {{ background-color: {BACKGROUND}; border: 1px solid {BORDER}; }}
            QLabel {{ color: {TEXT}; }}
            QPushButton {{
                background-color: {BACKGROUND_LIGHT}; color: {TEXT}; border: none; border-radius: 4px;
                padding: 10px 12px;
            }}
            QPushButton:hover, QPushButton[navFocus="true"] {{ background-color: {BACKGROUND_HOVER}; }}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        title = QLabel(f"Restart into {system}?")
        title.setStyleSheet("font-size: 15px; font-weight: bold;")
        layout.addWidget(title)
        text = QLabel(" ".join(filter(None, (note, "Everything open is closed. The restart after it comes back here."))))
        text.setStyleSheet(f"color: {TEXT_SECONDARY};")
        text.setWordWrap(True)
        layout.addWidget(text)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.restart_btn, self.cancel_btn = QPushButton("Restart"), QPushButton("Cancel")
        self._buttons = (self.restart_btn, self.cancel_btn)
        for btn, pressed in zip(self._buttons, (self.accept, self.reject)):
            btn.setAutoDefault(False)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # The focus is handle_nav_action's
            btn.clicked.connect(pressed)
            row.addWidget(btn, 1)
        layout.addLayout(row)
        self._index = 0
        self._show_focus()

    def _show_focus(self):
        for i, btn in enumerate(self._buttons):
            btn.setProperty("navFocus", i == self._index)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def handle_nav_action(self, action: GamepadAction):
        """Called by NavigationManager for d-pad/arrows, A/Enter, B/Escape."""
        if action in (GamepadAction.LEFT, GamepadAction.UP):
            self._index = 0
        elif action in (GamepadAction.RIGHT, GamepadAction.DOWN):
            self._index = 1
        elif action == GamepadAction.SELECT:
            self._buttons[self._index].click()
            return
        elif action == GamepadAction.BACK:
            self.reject()
            return
        self._show_focus()
