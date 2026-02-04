"""Navigation manager for keyboard and gamepad input."""

import logging
from enum import Enum, auto

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QListWidget

from .gamepad import GamepadAction, GamepadManager, SDL2_AVAILABLE

log = logging.getLogger("ui.input.navigation")


class FocusPanel(Enum):
    """UI panels that can have focus."""
    SIDEBAR = auto()
    DETAIL = auto()


class NavigationManager(QObject):
    """Manages navigation for the UI."""

    focus_changed = pyqtSignal(FocusPanel)
    select_pressed = pyqtSignal()
    back_pressed = pyqtSignal()
    start_pressed = pyqtSignal()
    source_filter_prev = pyqtSignal()
    source_filter_next = pyqtSignal()
    scrolling_started = pyqtSignal()
    direction_released = pyqtSignal()
    controller_status = pyqtSignal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._gamepad = GamepadManager(self) if SDL2_AVAILABLE else None
        self._current_focus = FocusPanel.SIDEBAR
        self._sidebar_list: QListWidget | None = None
        self._detail_panel = None

        if self._gamepad:
            self._gamepad.action_triggered.connect(self._on_action)
            self._gamepad.direction_released.connect(self.direction_released)
            self._gamepad.controller_status_changed.connect(self.controller_status)

    def set_sidebar_list(self, list_widget: QListWidget):
        self._sidebar_list = list_widget

    def set_detail_panel(self, detail_panel):
        self._detail_panel = detail_panel

    def start(self):
        if self._gamepad:
            self._gamepad.start()

    def stop(self):
        if self._gamepad:
            self._gamepad.stop()

    @property
    def current_focus(self) -> FocusPanel:
        return self._current_focus

    @property
    def has_controller(self) -> bool:
        return self._gamepad is not None and self._gamepad.is_enabled

    def set_focus(self, panel: FocusPanel):
        if panel != self._current_focus:
            self._current_focus = panel
            self.focus_changed.emit(panel)

    def _on_action(self, action: GamepadAction):
        handlers = {
            GamepadAction.UP: self._nav_up,
            GamepadAction.DOWN: self._nav_down,
            GamepadAction.LEFT: self._nav_left,
            GamepadAction.RIGHT: self._nav_right,
            GamepadAction.SELECT: self._on_select,
            GamepadAction.BACK: self.back_pressed.emit,
            GamepadAction.START: self.start_pressed.emit,
            GamepadAction.SHOULDER_L: self.source_filter_prev.emit,
            GamepadAction.SHOULDER_R: self.source_filter_next.emit,
        }
        handler = handlers.get(action)
        if handler:
            handler()

    def _nav_up(self):
        if self._current_focus == FocusPanel.SIDEBAR and self._sidebar_list:
            self.scrolling_started.emit()
            self._move_selection(-1)

    def _nav_down(self):
        if self._current_focus == FocusPanel.SIDEBAR and self._sidebar_list:
            self.scrolling_started.emit()
            self._move_selection(1)

    def _nav_left(self):
        if self._current_focus == FocusPanel.DETAIL:
            if self._detail_panel:
                mgr = self._detail_panel.get_button_manager()
                mgr.focus_prev()
            else:
                self.set_focus(FocusPanel.SIDEBAR)

    def _nav_right(self):
        if self._current_focus == FocusPanel.SIDEBAR:
            self.set_focus(FocusPanel.DETAIL)
        elif self._current_focus == FocusPanel.DETAIL and self._detail_panel:
            mgr = self._detail_panel.get_button_manager()
            mgr.focus_next()

    def _on_select(self):
        if self._current_focus == FocusPanel.DETAIL and self._detail_panel:
            mgr = self._detail_panel.get_button_manager()
            mgr.activate_focused()
        else:
            self.select_pressed.emit()

    def _move_selection(self, delta: int):
        if not self._sidebar_list:
            return

        count = self._sidebar_list.count()
        if count == 0:
            return

        current = self._sidebar_list.currentRow()
        new_row = max(0, min(count - 1, current + delta))

        if new_row != current:
            self._sidebar_list.setCurrentRow(new_row)
            self._sidebar_list.scrollToItem(self._sidebar_list.item(new_row))
            item = self._sidebar_list.item(new_row)
            if item:
                self._sidebar_list.itemClicked.emit(item)
