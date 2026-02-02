"""Navigation manager for keyboard and gamepad input.

Handles focus management between panels and list navigation.
"""

import logging
from enum import Enum, auto

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QWidget, QListWidget

from .gamepad import GamepadAction, GamepadManager, SDL2_AVAILABLE

log = logging.getLogger("launcher.navigation")


class FocusPanel(Enum):
    """UI panels that can have focus."""
    SIDEBAR = auto()
    DETAIL = auto()


class NavigationManager(QObject):
    """Manages navigation for the launcher UI.

    Handles:
    - Gamepad input translation to navigation actions
    - Focus switching between sidebar and detail panel
    - List navigation in sidebar

    Signals:
        focus_changed(FocusPanel): Emitted when focus moves to a different panel.
        select_pressed(): Emitted when select/confirm is pressed.
        back_pressed(): Emitted when back is pressed.
        start_pressed(): Emitted when start is pressed (launch game).
        source_filter_prev(): Emitted to go to previous source filter (LB).
        source_filter_next(): Emitted to go to next source filter (RB).
        controller_status(bool, str): Controller connected status and name.
    """

    focus_changed = pyqtSignal(FocusPanel)
    select_pressed = pyqtSignal()
    back_pressed = pyqtSignal()
    start_pressed = pyqtSignal()
    source_filter_prev = pyqtSignal()
    source_filter_next = pyqtSignal()
    scrolling_started = pyqtSignal()  # Emitted when controller navigation starts
    direction_released = pyqtSignal()  # Emitted when user releases direction input
    controller_status = pyqtSignal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._gamepad = GamepadManager(self) if SDL2_AVAILABLE else None
        self._current_focus = FocusPanel.SIDEBAR
        self._sidebar_list: QListWidget | None = None
        self._detail_panel = None  # GameDetail widget for button navigation

        if self._gamepad:
            self._gamepad.action_triggered.connect(self._on_gamepad_action)
            self._gamepad.direction_released.connect(self.direction_released)
            self._gamepad.controller_status_changed.connect(self.controller_status)

    def set_sidebar_list(self, list_widget: QListWidget):
        """Set the sidebar list widget for navigation."""
        self._sidebar_list = list_widget

    def set_detail_panel(self, detail_panel):
        """Set the detail panel widget for button navigation."""
        self._detail_panel = detail_panel

    def start(self):
        """Start listening for input."""
        if self._gamepad:
            self._gamepad.start()
            log.info("Navigation manager started")

    def stop(self):
        """Stop listening for input."""
        if self._gamepad:
            self._gamepad.stop()
            log.info("Navigation manager stopped")

    @property
    def current_focus(self) -> FocusPanel:
        """Currently focused panel."""
        return self._current_focus

    @property
    def has_controller(self) -> bool:
        """Whether a controller is connected."""
        return self._gamepad is not None and self._gamepad.is_enabled

    def set_focus(self, panel: FocusPanel):
        """Set focus to a specific panel."""
        if panel != self._current_focus:
            old_focus = self._current_focus
            self._current_focus = panel
            log.debug(f"Focus changed to: {panel.name}")

            # Handle button focus in detail panel
            if self._detail_panel:
                if old_focus == FocusPanel.DETAIL:
                    self._detail_panel.set_button_focus(False)
                if panel == FocusPanel.DETAIL:
                    self._detail_panel.set_button_focus(True)

            self.focus_changed.emit(panel)

    def _on_gamepad_action(self, action: GamepadAction):
        """Handle gamepad navigation action."""
        if action == GamepadAction.UP:
            self._navigate_up()
        elif action == GamepadAction.DOWN:
            self._navigate_down()
        elif action == GamepadAction.LEFT:
            self._navigate_left()
        elif action == GamepadAction.RIGHT:
            self._navigate_right()
        elif action == GamepadAction.SELECT:
            # If in detail panel, activate the focused button
            if self._current_focus == FocusPanel.DETAIL and self._detail_panel:
                self._detail_panel.activate_focused_button()
            else:
                self.select_pressed.emit()
        elif action == GamepadAction.BACK:
            self.back_pressed.emit()
        elif action == GamepadAction.START:
            self.start_pressed.emit()
        elif action == GamepadAction.SHOULDER_L:
            # LB cycles source filter backward
            self.source_filter_prev.emit()
        elif action == GamepadAction.SHOULDER_R:
            # RB cycles source filter forward
            self.source_filter_next.emit()

    def _navigate_up(self):
        """Navigate up in current panel."""
        if self._current_focus == FocusPanel.SIDEBAR and self._sidebar_list:
            self.scrolling_started.emit()
            self._move_list_selection(-1)
        # Up does nothing in detail panel (buttons are horizontal)

    def _navigate_down(self):
        """Navigate down in current panel."""
        if self._current_focus == FocusPanel.SIDEBAR and self._sidebar_list:
            self.scrolling_started.emit()
            self._move_list_selection(1)
        # Down does nothing in detail panel (buttons are horizontal)

    def _navigate_left(self):
        """Navigate left - previous button in detail, or switch to sidebar."""
        if self._current_focus == FocusPanel.DETAIL:
            if self._detail_panel:
                # Try to navigate to previous button
                if not self._detail_panel.navigate_button(-1):
                    # At first button, switch to sidebar
                    self.set_focus(FocusPanel.SIDEBAR)

    def _navigate_right(self):
        """Navigate right - switch to detail, or next button in detail."""
        if self._current_focus == FocusPanel.SIDEBAR:
            self.set_focus(FocusPanel.DETAIL)
        elif self._current_focus == FocusPanel.DETAIL and self._detail_panel:
            # Navigate to next button (stays in detail even at last button)
            self._detail_panel.navigate_button(1)

    def _move_list_selection(self, delta: int):
        """Move selection in sidebar list."""
        if not self._sidebar_list:
            return

        count = self._sidebar_list.count()
        if count == 0:
            return

        current = self._sidebar_list.currentRow()
        if current < 0:
            # No selection, select first or last based on direction
            new_row = 0 if delta > 0 else count - 1
        else:
            new_row = current + delta

        # Clamp to valid range
        new_row = max(0, min(count - 1, new_row))

        if new_row != current:
            self._sidebar_list.setCurrentRow(new_row)
            self._sidebar_list.scrollToItem(self._sidebar_list.item(new_row))
            # Emit click to trigger selection
            item = self._sidebar_list.item(new_row)
            if item:
                self._sidebar_list.itemClicked.emit(item)

    def page_up(self):
        """Move selection up by a page (10 items)."""
        if self._current_focus == FocusPanel.SIDEBAR and self._sidebar_list:
            current = self._sidebar_list.currentRow()
            new_row = max(0, current - 10)
            self._sidebar_list.setCurrentRow(new_row)
            self._sidebar_list.scrollToItem(self._sidebar_list.item(new_row))
            item = self._sidebar_list.item(new_row)
            if item:
                self._sidebar_list.itemClicked.emit(item)

    def page_down(self):
        """Move selection down by a page (10 items)."""
        if self._current_focus == FocusPanel.SIDEBAR and self._sidebar_list:
            count = self._sidebar_list.count()
            current = self._sidebar_list.currentRow()
            new_row = min(count - 1, current + 10)
            self._sidebar_list.setCurrentRow(new_row)
            self._sidebar_list.scrollToItem(self._sidebar_list.item(new_row))
            item = self._sidebar_list.item(new_row)
            if item:
                self._sidebar_list.itemClicked.emit(item)
