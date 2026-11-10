"""Controller navigation state machine for the launcher UI."""

import logging
from enum import Enum, auto

from PyQt6.QtCore import Qt, QElapsedTimer, QEvent, QObject, QTimer, pyqtSignal
from PyQt6.QtWidgets import QAbstractSpinBox, QApplication, QLineEdit, QListWidget

from .gamepad import GamepadAction, GamepadManager, SDL2_AVAILABLE, REPEAT_DELAY, REPEAT_DELAY_INITIAL
from ..widget.scaled_host import focus_widget

log = logging.getLogger("ui.input.navigation")

# The game page loads when the held direction is released. This is only a fallback
# in case a release never arrives (e.g. the window lost focus mid-hold); it must be
# longer than any key repeat delay, or the page would load mid-hold.
SCROLL_SETTLE_MS = 1500
# Left in the game list: scroll back to the top at a constant speed (the whole
# 1212-game list in ~6.7 s)
TO_TOP_ROWS_PER_SEC = 180
TO_TOP_FRAME_MS = 16


class FocusPanel(Enum):
    SIDEBAR = auto()
    DETAIL = auto()


class SidebarZone(Enum):
    """Sub-focus zones within the sidebar, top to bottom."""
    SEARCH = auto()
    FILTER = auto()
    LIST = auto()


class NavigationManager(QObject):
    """Two-panel focus model driven by gamepad input (or the keyboard: arrows,
    Enter = A, Escape = B).

    SIDEBAR: d-pad up/down scrolls the game list, left scrolls back to its top.
             At the top of the list, up moves focus to the Filter dropdown, then
             the search box (A starts typing; Enter/Down/B leave it).  Right from
             search/filter goes to the window buttons (Left from Minimize comes back).  A on Filter
             opens the popup; up/down scrolls it; A selects; B cancels.
             Right enters DETAIL.
    DETAIL:  left/right cycles action buttons, left past the first button
             returns to SIDEBAR.  A activates the focused button.
    Global:  B returns to SIDEBAR list, shoulders cycle filters,
             Back+Start quits.
    """

    # --- signals ---
    focus_changed = pyqtSignal(FocusPanel)
    shoulder_prev = pyqtSignal()
    shoulder_next = pyqtSignal()
    quit_requested = pyqtSignal()
    controller_status = pyqtSignal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._gamepad = GamepadManager(self) if SDL2_AVAILABLE else None
        self._suspended = False  # set_suspended: controller ignored
        self._panel = FocusPanel.SIDEBAR
        self._sidebar_zone = SidebarZone.LIST

        # Widget references (set once at startup)
        self._sidebar_list: QListWidget | None = None
        self._sidebar = None   # Sidebar widget — has highlight helpers
        self._detail = None    # GameDetail — has focus_*_button helpers

        # Dropdown popup state
        self._filter_popup_open = False
        self._filter_popup_index = 0

        # Scroll-settle: while the user is holding a direction on the sidebar
        # we delay loading the full game detail until they stop.
        self._scrolling = False
        self._settle_timer = QTimer(self)
        self._settle_timer.setSingleShot(True)
        self._settle_timer.setInterval(SCROLL_SETTLE_MS)
        self._settle_timer.timeout.connect(self._on_scroll_settled)
        self._settle_callback = None  # set by caller

        # Held arrow key repeat (see eventFilter)
        self._key_repeat_timer = QTimer(self)
        self._key_repeat_timer.timeout.connect(self._on_key_repeat)
        self._held_key = None
        self._held_key_action: GamepadAction | None = None

        # Left in the game list: scroll to the top (see _jump_to_top)
        self._to_top_timer = QTimer(self)
        self._to_top_timer.setInterval(TO_TOP_FRAME_MS)
        self._to_top_timer.timeout.connect(self._scroll_to_top_step)
        self._to_top_clock = QElapsedTimer()
        self._to_top_from = 0

        if self._gamepad:
            self._gamepad.action_triggered.connect(self._on_action)
            self._gamepad.direction_released.connect(self._on_direction_released)
            self._gamepad.controller_status_changed.connect(self.controller_status)

    # --- public setup ---

    def set_sidebar_list(self, list_widget: QListWidget):
        self._sidebar_list = list_widget

    def set_sidebar(self, sidebar):
        self._sidebar = sidebar

    def set_detail_panel(self, detail):
        self._detail = detail

    def set_scroll_settle_callback(self, callback):
        """Called when the user stops scrolling (direction released or timer)."""
        self._settle_callback = callback

    def set_suspended(self, suspended: bool):
        """Ignore the controller (e.g. while a game is being played: its input is
        the game's). The keyboard only reaches the active window anyway."""
        self._suspended = suspended

    def start(self):
        QApplication.instance().installEventFilter(self)
        if self._gamepad:
            self._gamepad.start()

    def stop(self):
        self._stop_scroll_to_top()
        self._stop_key_repeat()
        app = QApplication.instance()
        if app:
            app.removeEventFilter(self)
        self._settle_timer.stop()
        if self._gamepad:
            self._gamepad.stop()

    # --- keyboard ---
    # Arrow keys, Enter and Escape drive the same navigation as the d-pad, A and B.
    # Filtered app-wide while the main window is active; left alone while a dialog
    # or another popup is open, and Left/Right stay with a focused text field
    # holding text (the search box) so editing works.

    _KEY_ACTIONS = {
        Qt.Key.Key_Up: GamepadAction.UP,
        Qt.Key.Key_Down: GamepadAction.DOWN,
        Qt.Key.Key_Left: GamepadAction.LEFT,
        Qt.Key.Key_Right: GamepadAction.RIGHT,
        Qt.Key.Key_Return: GamepadAction.SELECT,
        Qt.Key.Key_Enter: GamepadAction.SELECT,
        Qt.Key.Key_Escape: GamepadAction.BACK,
    }
    # Keys left to a text field holding text (Enter isn't: it finishes typing the search)
    _TEXT_KEYS = {Qt.Key.Key_Left, Qt.Key.Key_Right}
    _DIRECTION_KEYS = {Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Right}

    @staticmethod
    def _nav_dialog():
        """The open modal dialog, if it takes navigation actions (handle_nav_action)."""
        modal = QApplication.instance().activeModalWidget()
        return modal if hasattr(modal, "handle_nav_action") else None

    def _keyboard_applies(self, key) -> bool:
        app = QApplication.instance()
        if self._filter_popup_open:
            return True  # Our own filter popup handling (same as with the d-pad)
        if self._nav_dialog() is not None:
            focus = focus_widget()
            # Left/Right stay with a text field being typed in
            return not (key in self._TEXT_KEYS and isinstance(focus, QLineEdit) and focus.text())
        if app.activeModalWidget() is not None or app.activePopupWidget() is not None:
            return False
        if app.activeWindow() is not self.parent():
            return False
        focus = focus_widget()
        if key in self._TEXT_KEYS and (
            (isinstance(focus, QLineEdit) and focus.text()) or isinstance(focus, QAbstractSpinBox)
        ):
            return False  # Editing text (an empty search box has nothing to edit)
        return True

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        etype = event.type()
        if etype not in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            return super().eventFilter(obj, event)
        key = event.key()
        action = self._KEY_ACTIONS.get(key)
        if action is None or event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
            return super().eventFilter(obj, event)
        if not self._keyboard_applies(key):
            return super().eventFilter(obj, event)
        # The system's key repeat is ignored: held arrow keys repeat on our own timer
        # with the d-pad's timing (no long pause after the first step)
        if event.isAutoRepeat():
            return True
        if etype == QEvent.Type.KeyPress:
            self._on_action(action)
            if key in self._DIRECTION_KEYS:
                self._held_key, self._held_key_action = key, action
                self._key_repeat_timer.start(REPEAT_DELAY_INITIAL)
        elif key in self._DIRECTION_KEYS:
            if key == self._held_key:
                self._stop_key_repeat()
            self._on_direction_released()
        return True

    def _on_key_repeat(self):
        if self._held_key_action is None:
            return
        self._key_repeat_timer.setInterval(REPEAT_DELAY)
        self._on_action(self._held_key_action)

    def _stop_key_repeat(self):
        self._key_repeat_timer.stop()
        self._held_key = self._held_key_action = None

    # --- properties ---

    @property
    def current_focus(self) -> FocusPanel:
        return self._panel

    @property
    def has_controller(self) -> bool:
        return self._gamepad is not None and self._gamepad.is_enabled

    # --- focus management ---

    def set_focus(self, panel: FocusPanel):
        if panel == self._panel:
            return
        log.debug("focus: %s -> %s", self._panel.name, panel.name)
        old = self._panel
        self._panel = panel
        if panel == FocusPanel.DETAIL and self._detail:
            self._detail.reset_button_focus()
            self._set_sidebar_zone(SidebarZone.LIST)
        elif old == FocusPanel.DETAIL and self._detail:
            self._detail.clear_button_focus()
        if panel == FocusPanel.SIDEBAR:
            self._sidebar_zone = SidebarZone.LIST
        self.focus_changed.emit(panel)

    def _set_sidebar_zone(self, zone: SidebarZone):
        if zone == self._sidebar_zone:
            return
        old = self._sidebar_zone
        log.debug("sidebar zone: %s -> %s", old.name, zone.name)
        self._sidebar_zone = zone
        if self._sidebar:
            self._sidebar.set_filter_highlighted(zone == SidebarZone.FILTER)
            self._sidebar.set_search_highlighted(zone == SidebarZone.SEARCH)
            if old == SidebarZone.SEARCH and self._sidebar_list:
                self._sidebar_list.setFocus()  # Done typing: keys back to navigation
            # Dim the game list selection when focus leaves LIST
            self._sidebar.set_sidebar_focused(zone == SidebarZone.LIST)

    # --- input dispatch ---

    def _on_action(self, action: GamepadAction):
        if self._suspended:
            return
        log.debug("action: %s  panel=%s  zone=%s  scrolling=%s  popup=%s",
                  action.name, self._panel.name, self._sidebar_zone.name,
                  self._scrolling, self._filter_popup_open)

        # A dialog taking navigation actions (e.g. Change Art) gets them all
        dialog = self._nav_dialog()
        if dialog is not None:
            self._stop_scroll_to_top()
            dialog.handle_nav_action(action)
            return

        # Any other input stops the scroll back to the top (Left keeps it going)
        if action != GamepadAction.LEFT:
            self._stop_scroll_to_top()

        # If filter popup is open, intercept navigation
        if self._filter_popup_open:
            self._handle_filter_popup(action)
            return

        _dispatch = {
            GamepadAction.UP:         self._nav_up,
            GamepadAction.DOWN:       self._nav_down,
            GamepadAction.LEFT:       self._nav_left,
            GamepadAction.RIGHT:      self._nav_right,
            GamepadAction.SELECT:     self._on_select,
            GamepadAction.BACK:       self._on_back,
            GamepadAction.SHOULDER_L: self.shoulder_prev.emit,
            GamepadAction.SHOULDER_R: self.shoulder_next.emit,
            GamepadAction.QUIT:       self.quit_requested.emit,
        }
        handler = _dispatch.get(action)
        if handler:
            handler()

    # --- sidebar navigation ---

    def _nav_up(self):
        if self._panel == FocusPanel.DETAIL:
            if self._detail:
                self._detail.focus_up()
            return

        if self._panel != FocusPanel.SIDEBAR:
            return

        if self._sidebar_zone == SidebarZone.LIST:
            lst = self._sidebar_list
            if lst and lst.currentRow() <= 0:
                # At top of list — move to the filter dropdown
                self._set_sidebar_zone(SidebarZone.FILTER)
            else:
                self._scroll_sidebar(-1)
        elif self._sidebar_zone == SidebarZone.FILTER:
            self._set_sidebar_zone(SidebarZone.SEARCH)
        # SEARCH + UP: do nothing (already at top)

    def _nav_down(self):
        if self._panel == FocusPanel.DETAIL:
            if self._detail:
                self._detail.focus_down()
            return

        if self._panel != FocusPanel.SIDEBAR:
            return

        if self._sidebar_zone == SidebarZone.SEARCH:
            self._set_sidebar_zone(SidebarZone.FILTER)
        elif self._sidebar_zone == SidebarZone.FILTER:
            self._set_sidebar_zone(SidebarZone.LIST)
        else:
            self._scroll_sidebar(1)

    def _scroll_sidebar(self, delta: int, auto: bool = False):
        lst = self._sidebar_list
        if not lst or lst.count() == 0:
            return
        if not auto:
            self._stop_scroll_to_top()  # Up/Down during the scroll to the top takes over

        row = max(0, min(lst.count() - 1, lst.currentRow() + delta))
        if row == lst.currentRow():
            return

        self._scrolling = True
        log.debug("scroll: row %d -> %d  (delta=%d)", lst.currentRow(), row, delta)
        lst.setCurrentRow(row)
        lst.scrollToItem(lst.item(row))
        item = lst.item(row)
        if item:
            lst.itemClicked.emit(item)

        # Restart settle timer — detail loads once scrolling stops.
        self._settle_timer.start()

    def _on_direction_released(self):
        log.debug("direction_released  scrolling=%s", self._scrolling)
        if self._to_top_timer.isActive():
            return  # Letting go of Left: the scroll to the top keeps going
        if self._scrolling:
            self._settle_timer.stop()
            self._on_scroll_settled()

    def _on_scroll_settled(self):
        if not self._scrolling:
            return
        log.debug("scroll_settled — loading detail")
        self._scrolling = False
        if self._settle_callback:
            self._settle_callback()

    @property
    def is_scrolling(self) -> bool:
        return self._scrolling

    # --- sidebar select ---

    def _on_select(self):
        if self._panel == FocusPanel.SIDEBAR:
            if self._sidebar_zone == SidebarZone.FILTER:
                self._open_filter_popup()
            elif self._sidebar_zone == SidebarZone.SEARCH and self._sidebar:
                box = self._sidebar.search_box
                if box.hasFocus():
                    self._set_sidebar_zone(SidebarZone.LIST)  # Enter: done typing, on to the results
                else:
                    box.setFocus()  # Start typing
                    box.selectAll()
            elif self._search_has_focus():
                self._sidebar_list.setFocus()  # Clicked into the search box: Enter finishes typing
        elif self._panel == FocusPanel.DETAIL and self._detail:
            self._detail.activate_focused()

    # --- filter popup ---

    def _open_filter_popup(self):
        if not self._sidebar:
            return
        combo = self._sidebar.source_filter
        self._filter_popup_index = combo.currentIndex()
        combo.showPopup()
        self._filter_popup_open = True
        log.debug("filter popup opened at index %d", self._filter_popup_index)

    def _close_filter_popup(self, apply: bool):
        if not self._sidebar:
            return
        combo = self._sidebar.source_filter
        if apply:
            combo.setCurrentIndex(self._filter_popup_index)
            log.debug("filter popup: selected index %d", self._filter_popup_index)
        combo.hidePopup()
        self._filter_popup_open = False

    def _handle_filter_popup(self, action: GamepadAction):
        if not self._sidebar:
            return
        combo = self._sidebar.source_filter

        if action == GamepadAction.UP:
            idx = self._filter_popup_index - 1
            while idx >= 0:
                data = combo.itemData(idx)
                if isinstance(data, str) and data.startswith("__separator"):
                    idx -= 1
                else:
                    break
            if idx >= 0:
                self._filter_popup_index = idx
                combo.view().setCurrentIndex(combo.model().index(idx, 0))

        elif action == GamepadAction.DOWN:
            idx = self._filter_popup_index + 1
            while idx < combo.count():
                data = combo.itemData(idx)
                if isinstance(data, str) and data.startswith("__separator"):
                    idx += 1
                else:
                    break
            if idx < combo.count():
                self._filter_popup_index = idx
                combo.view().setCurrentIndex(combo.model().index(idx, 0))

        elif action == GamepadAction.SELECT:
            self._close_filter_popup(apply=True)

        elif action == GamepadAction.BACK:
            self._close_filter_popup(apply=False)

    # --- detail navigation ---

    def _nav_left(self):
        if self._panel == FocusPanel.DETAIL:
            if not self._detail:
                return
            from_window = self._detail.window_row_focused()
            if not self._detail.focus_prev_button():
                self.set_focus(FocusPanel.SIDEBAR)
                if from_window:
                    # Window buttons sit level with the search box: Left from Minimize goes there
                    self._set_sidebar_zone(SidebarZone.SEARCH)
        elif self._panel == FocusPanel.SIDEBAR and self._sidebar_zone == SidebarZone.LIST:
            self._jump_to_top()

    def _jump_to_top(self):
        """Left in the game list: scroll back up to the first game at a constant
        TO_TOP_ROWS_PER_SEC, highlighting the games on the way (like holding Up, just
        faster). The page loads once at the top."""
        lst = self._sidebar_list
        if not lst or lst.count() == 0 or lst.currentRow() == 0:
            return
        if self._to_top_timer.isActive():
            return  # Already on its way up
        self._to_top_from = lst.currentRow()
        self._to_top_clock.start()
        self._to_top_timer.start()

    def _scroll_to_top_step(self):
        lst = self._sidebar_list
        if not lst:
            self._stop_scroll_to_top()
            return
        travelled = int(self._to_top_clock.elapsed() * TO_TOP_ROWS_PER_SEC / 1000)
        target = max(0, self._to_top_from - travelled)
        if target < lst.currentRow():
            self._scroll_sidebar(target - lst.currentRow(), auto=True)
        if lst.currentRow() <= 0:
            self._stop_scroll_to_top()
            self._on_direction_released()  # Arrived: like letting go of Up

    def _stop_scroll_to_top(self):
        self._to_top_timer.stop()

    def _nav_right(self):
        if self._panel == FocusPanel.SIDEBAR:
            if self._sidebar_zone == SidebarZone.LIST:
                self.set_focus(FocusPanel.DETAIL)
            elif self._sidebar_zone in (SidebarZone.SEARCH, SidebarZone.FILTER):
                # Top of the sidebar -> window buttons in the top-right corner
                self.set_focus(FocusPanel.DETAIL)
                if self._detail:
                    self._detail.focus_window_row()
        elif self._panel == FocusPanel.DETAIL and self._detail:
            self._detail.focus_next_button()

    def _on_back(self):
        if self._panel == FocusPanel.DETAIL:
            if self._detail and getattr(self._detail, "handle_back", lambda: False)():
                return  # Backed out of something in the detail panel (storage)
            self.set_focus(FocusPanel.SIDEBAR)
        elif self._sidebar_zone != SidebarZone.LIST:
            self._set_sidebar_zone(SidebarZone.LIST)
        elif self._search_has_focus():
            self._sidebar_list.setFocus()

    def _search_has_focus(self) -> bool:
        return bool(self._sidebar and self._sidebar_list and self._sidebar.search_box.hasFocus())
