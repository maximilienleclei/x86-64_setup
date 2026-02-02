"""Button styling and focus handling for game detail panel."""

from PyQt6.QtWidgets import QPushButton

from ..themes import STEAM_TEXT

# Button colors
PLAY_BUTTON_GREEN = "#2e7d32"
PLAY_BUTTON_GREEN_HOVER = "#388e3c"
SETUP_BUTTON_GREY = "#4a4a4a"
SETUP_BUTTON_GREY_HOVER = "#5a5a5a"

# Button styles
SECONDARY_BTN_STYLE = f"""
    QPushButton {{
        background-color: rgba(45, 45, 45, 0.8);
        color: {STEAM_TEXT};
        border: 2px solid transparent;
        border-radius: 4px;
        padding: 8px 16px;
        font-size: 12px;
    }}
    QPushButton:hover {{
        background-color: rgba(64, 64, 64, 0.9);
    }}
"""

SECONDARY_BTN_FOCUSED_STYLE = f"""
    QPushButton {{
        background-color: rgba(64, 64, 64, 0.9);
        color: {STEAM_TEXT};
        border: 2px solid #4a9eff;
        border-radius: 4px;
        padding: 8px 16px;
        font-size: 12px;
    }}
"""


def get_play_button_style(configured: bool, focused: bool = False) -> str:
    """Get stylesheet for play button based on state.

    Args:
        configured: Whether the game has a launch config.
        focused: Whether the button has controller focus.
    """
    if focused and configured:
        return f"""
            QPushButton {{
                background-color: {PLAY_BUTTON_GREEN};
                color: white;
                border: 2px solid #4a9eff;
                border-radius: 4px;
                padding: 8px 16px;
                font-size: 12px;
                font-weight: bold;
                text-align: left;
            }}
        """
    elif configured:
        return f"""
            QPushButton {{
                background-color: {PLAY_BUTTON_GREEN};
                color: white;
                border: 2px solid transparent;
                border-radius: 4px;
                padding: 8px 16px;
                font-size: 12px;
                font-weight: bold;
                text-align: left;
            }}
            QPushButton:hover {{
                background-color: {PLAY_BUTTON_GREEN_HOVER};
            }}
        """
    else:
        return f"""
            QPushButton {{
                background-color: {SETUP_BUTTON_GREY};
                color: #666666;
                border: 2px solid transparent;
                border-radius: 4px;
                padding: 8px 16px;
                font-size: 12px;
                font-weight: bold;
                text-align: left;
            }}
            QPushButton:disabled {{
                background-color: {SETUP_BUTTON_GREY};
                color: #666666;
            }}
        """


class ButtonFocusManager:
    """Manages controller focus navigation between buttons."""

    def __init__(self, buttons: list[QPushButton], play_button: QPushButton | None = None):
        """Initialize the focus manager.

        Args:
            buttons: List of buttons to manage (in navigation order).
            play_button: The play button (has special styling).
        """
        self._buttons = buttons
        self._play_button = play_button
        self._focused_index: int = 0
        self._focus_active: bool = False
        self._game_configured: bool = False

    def set_game_configured(self, configured: bool):
        """Update game configuration state."""
        self._game_configured = configured
        self._update_play_button_style()

    def _get_visible_buttons(self) -> list[QPushButton]:
        """Get list of visible and enabled buttons."""
        return [btn for btn in self._buttons if btn.isVisible() and btn.isEnabled()]

    def set_focus(self, focused: bool):
        """Set or clear focus on buttons."""
        self._focus_active = focused
        if focused:
            visible = self._get_visible_buttons()
            if visible:
                self._focused_index = 0
                self._apply_focus_style(visible[0])
        else:
            self._clear_all_focus_styles()

    def navigate(self, delta: int) -> bool:
        """Navigate between buttons.

        Args:
            delta: -1 for previous, +1 for next

        Returns:
            True if navigation occurred, False if at boundary.
        """
        visible = self._get_visible_buttons()
        if not visible:
            return False

        old_index = self._focused_index
        new_index = self._focused_index + delta

        if new_index < 0 or new_index >= len(visible):
            return False

        # Clear current focus
        if 0 <= old_index < len(visible):
            self._clear_focus_style(visible[old_index])

        # Move to new button
        self._focused_index = new_index
        self._apply_focus_style(visible[self._focused_index])
        return True

    def activate(self):
        """Click the currently focused button."""
        visible = self._get_visible_buttons()
        if visible and 0 <= self._focused_index < len(visible):
            visible[self._focused_index].click()

    def _apply_focus_style(self, button: QPushButton):
        """Apply focused style to a button."""
        if button == self._play_button:
            button.setStyleSheet(get_play_button_style(self._game_configured, focused=True))
        else:
            button.setStyleSheet(SECONDARY_BTN_FOCUSED_STYLE)

    def _clear_focus_style(self, button: QPushButton):
        """Clear focused style from a button."""
        if button == self._play_button:
            button.setStyleSheet(get_play_button_style(self._game_configured, focused=False))
        else:
            button.setStyleSheet(SECONDARY_BTN_STYLE)

    def _clear_all_focus_styles(self):
        """Clear focus styles from all buttons."""
        for btn in self._buttons:
            self._clear_focus_style(btn)

    def _update_play_button_style(self):
        """Update play button style based on config state."""
        if self._play_button is None:
            return

        visible = self._get_visible_buttons()
        is_focused = (
            self._focus_active
            and visible
            and 0 <= self._focused_index < len(visible)
            and visible[self._focused_index] == self._play_button
        )

        self._play_button.setStyleSheet(
            get_play_button_style(self._game_configured, focused=is_focused)
        )

    @property
    def is_active(self) -> bool:
        """Whether button focus is currently active."""
        return self._focus_active
