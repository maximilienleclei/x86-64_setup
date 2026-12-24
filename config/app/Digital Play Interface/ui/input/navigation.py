"""Controller navigation state machine for the launcher UI."""

import logging
from enum import Enum, auto

from PyQt6.QtCore import Qt, QElapsedTimer, QEvent, QObject, QPoint, QTimer, pyqtSignal
from PyQt6.QtWidgets import QAbstractSpinBox, QApplication, QLineEdit, QListWidget, QWidget

from .input_mode import mode as input_mode
from .gamepad import GamepadAction, GamepadManager, SDL2_AVAILABLE, REPEAT_DELAY, REPEAT_DELAY_INITIAL
from ..widget.scaled_host import focus_widget

log = logging.getLogger("ui.input.navigation")

# The game page loads when the held direction is released. This is only a fallback
# in case a release never arrives (e.g. the window lost focus mid-hold); it must be
# longer than any key repeat delay, or the page would load mid-hold.
SCROLL_SETTLE_MS = 1500
# Up twice quickly in the game list: scroll to the top (Down twice: to the bottom) at a constant speed,
# faster for a longer way: never more than TO_END_MAX_S (the whole 1212-game list in 1 s, not ~6.7 s)
TO_END_ROWS_PER_SEC = 180
TO_END_MAX_S = 1.0
TO_END_FRAME_MS = 16
# The same in the platforms' column: a platform at a time, slowly enough to be followed, never longer than
# TO_END_MAX_S
PLATFORMS_TO_END_PER_SEC = 25
DOUBLE_TAP_MS = 150  # Two presses of a direction (let go in between) this close: a double tap (300, 180 triggered while
# stepping; 100 too quick to do; 130 a bit quick)


class FocusPanel(Enum):
    SIDEBAR = auto()
    DETAIL = auto()


class SidebarZone(Enum):
    """Sub-focus zones within the sidebar, top to bottom."""
    SEARCH = auto()
    FILTER = auto()
    LIST = auto()
    PLATFORMS = auto()  # The platforms' column, down the left edge


class NavigationManager(QObject):
    """Two-panel focus model driven by gamepad input (or the keyboard: arrows,
    Enter = A, Escape = B).

    SIDEBAR: d-pad up/down scrolls the game list; up twice quickly scrolls to its top, down
             twice to its bottom (the platforms' column: its first / last platform).
             At the top of the list, up moves focus to the filter (its cursor on its last
             line: the d-pad moves it cell to cell, A chooses; up from its first line), then
             the search box (A starts typing; Enter/Down/B leave it).  Right from the search box
             goes to the window buttons (Left from Minimize comes back, to the search box), from the
             filter's last cell to the game's page (as from the list). Left from the list, the search box or the filter's first
             cell enters the platforms' column on the platform level with it (up/down, A chooses;
             Right goes to what's level with it: the search box, the filter's line or that game (no game
             listed: the filter);
             A on a platform chooses it and goes to its games (the shown game if it's one, else the first);
             B back to the list). Right, or A, from the list enters DETAIL.
    DETAIL:  left/right cycles action buttons, left past the first button
             returns to SIDEBAR.  A activates the focused button.
    Mouse:   a click moves the focus to what it clicked (its panel, zone, button or cell): one focus.
             The last input used shows (input_mode): an action hides the pointer and the hover, the
             mouse moved, clicked or scrolled hides the focus.
    Typing:  a letter, digit or sign typed outside a text field starts a new search with it (the search
             box focused, its old text replaced).
    Global:  B returns to SIDEBAR list and clears the platform, the source and the search (not the
             order; not when it backs out of something in the detail panel; typing in the search box with
             text in it: only that text, the next B the rest); the shoulders do nothing here. No controller combo quits the
             interface: Start + Select closes games (x86-64_setup's controller_close), never this.
    """

    # --- signals ---
    focus_changed = pyqtSignal(FocusPanel)
    players_changed = pyqtSignal(list)  # The controllers connected: [(player, kind, controller, device)] (ControllerBar)
    button_pressed = pyqtSignal(int, str)  # A press on any of them: player, button
    battery_changed = pyqtSignal(int, str)  # A controller's charge: controller, level (gamepad.BATTERY_LEVELS)
    walked = pyqtSignal(int, float, float)  # A player not navigating walks its label: controller, direction
    aimed = pyqtSignal(int, float, float)  # ... and turns it with its right stick: controller, where it points
    kicked = pyqtSignal(int)  # ... kicks with it (both triggers): controller
    dashed = pyqtSignal(int)  # ... dashes with it (both shoulder buttons): controller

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

        # Up / Down twice in the game list: scroll to its top / bottom (see _scroll_to_end)
        self._to_end_timer = QTimer(self)
        self._to_end_timer.setInterval(TO_END_FRAME_MS)
        self._to_end_timer.timeout.connect(self._scroll_to_end_step)
        self._to_end_clock = QElapsedTimer()
        # Up / Down twice in the platforms' column: to its first / last platform, a step at a time
        self._platforms_timer = QTimer(self)
        self._platforms_timer.timeout.connect(self._platforms_to_end_step)
        self._platforms_direction = 0
        self._to_end_from = 0
        self._to_end_direction = 0  # -1: to the top, 1: to the bottom
        self._to_end_rate = TO_END_ROWS_PER_SEC  # This trip's rows per second (_scroll_to_end)

        # Double taps: a direction pressed again (let go in between) within DOUBLE_TAP_MS
        self._tap_clock = QElapsedTimer()
        self._tap_clock.start()
        self._last_tap: tuple[GamepadAction, int] | None = None
        self._released = True  # No direction held (a repeat of a held one isn't a tap)
        self._double = False  # The action being handled is a double tap
        self._mouse_at = None  # The pointer's last global position (a move to elsewhere: the mouse is used)

        if self._gamepad:
            self._gamepad.action_triggered.connect(self._on_action)
            self._gamepad.direction_released.connect(self._on_direction_released)
            self._gamepad.players_changed.connect(self.players_changed)
            self._gamepad.button_pressed.connect(self.button_pressed)
            self._gamepad.battery_changed.connect(self.battery_changed)
            self._gamepad.walked.connect(self._on_walked)
            self._gamepad.aimed.connect(self._on_aimed)
            self._gamepad.kicked.connect(lambda controller: self._suspended or self.kicked.emit(controller))
            self._gamepad.dashed.connect(lambda controller: self._suspended or self.dashed.emit(controller))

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

    def _on_walked(self, controller: int, x: float, y: float):
        """A label walked, except while a game runs (it stands then: nothing animates behind the game)."""
        self.walked.emit(controller, *((0.0, 0.0) if self._suspended else (x, y)))

    def _on_aimed(self, controller: int, x: float, y: float):
        """A label turned, except while a game runs (as _on_walked)."""
        self.aimed.emit(controller, *((0.0, 0.0) if self._suspended else (x, y)))

    def stop(self):
        self._stop_scroll_to_end()
        self._stop_platforms_to_end()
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
        if etype == QEvent.Type.MouseMove:
            at = event.globalPosition()
            if self._mouse_at is not None and at != self._mouse_at:
                input_mode.use_mouse()
            self._mouse_at = at
        elif etype in (QEvent.Type.MouseButtonPress, QEvent.Type.Wheel):
            input_mode.use_mouse()
        if etype == QEvent.Type.MouseButtonPress and isinstance(obj, QWidget):
            self._follow_click(obj)  # (Before the widget handles it: a filter's cell moves its cursor after)
        if etype not in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            return super().eventFilter(obj, event)
        if etype == QEvent.Type.KeyPress and self._type_into_search(event):
            return True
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

    def _type_into_search(self, event) -> bool:
        """A letter, a digit or a sign typed anywhere in the main window but in a text field: a new search,
        as A on the search box (its text selected, so replaced), with that character in it."""
        text = event.text()
        if (self._suspended or self._sidebar is None or not text or not text.isprintable() or text.isspace()
                or event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
                                        | Qt.KeyboardModifier.MetaModifier)):
            return False
        app = QApplication.instance()
        if (app.activeModalWidget() is not None or app.activePopupWidget() is not None
                or app.activeWindow() is not self.parent()):
            return False
        if isinstance(focus_widget(), (QLineEdit, QAbstractSpinBox)):
            return False  # Already typing (the search box itself included)
        self._stop_key_repeat()
        self._stop_scroll_to_end()
        input_mode.use_keys()
        self.set_focus(FocusPanel.SIDEBAR)
        self._set_sidebar_zone(SidebarZone.SEARCH)
        box = self._sidebar.search_box
        box.setFocus()
        box.selectAll()
        box.insert(text)
        return True

    def _on_key_repeat(self):
        if self._held_key_action is None:
            return
        self._key_repeat_timer.setInterval(REPEAT_DELAY)
        self._on_action(self._held_key_action)

    def _stop_key_repeat(self):
        self._key_repeat_timer.stop()
        self._held_key = self._held_key_action = None

    # --- the mouse ---

    def _follow_click(self, widget: QWidget):
        """One focus, the controller's and the mouse's: a click moves the controller's focus to what it
        clicked (its zone, its button; a filter's cell and a storage row follow the click themselves)."""
        if self._suspended or self._nav_dialog() is not None:
            return
        sidebar, detail = self._sidebar, self._detail
        if sidebar is not None:
            zones = ((SidebarZone.SEARCH, sidebar.search_box), (SidebarZone.FILTER, sidebar.filter_bar),
                     (SidebarZone.PLATFORMS, sidebar.platform_bar), (SidebarZone.LIST, sidebar.game_list))
            for zone, zone_widget in zones:
                if zone_widget is widget or zone_widget.isAncestorOf(widget):
                    self._stop_scroll_to_end()
                    self.set_focus(FocusPanel.SIDEBAR)
                    self._set_sidebar_zone(zone)
                    return
        if detail is not None:
            target = detail.nav_target(widget)
            if target is not None:
                self._set_sidebar_zone(SidebarZone.LIST)  # (Leaves the filter, search box, platforms)
                self.set_focus(FocusPanel.DETAIL)
                detail.focus_target(target)

    # --- properties ---

    @property
    def current_focus(self) -> FocusPanel:
        return self._panel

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
        from_below = old == SidebarZone.LIST
        log.debug("sidebar zone: %s -> %s", old.name, zone.name)
        self._sidebar_zone = zone
        if self._sidebar:
            self._sidebar.set_filter_highlighted(zone == SidebarZone.FILTER, from_below)
            self._sidebar.set_platforms_highlighted(zone == SidebarZone.PLATFORMS)
            self._sidebar.set_search_highlighted(zone == SidebarZone.SEARCH)
            if old == SidebarZone.SEARCH and self._sidebar_list is not None:  # (Even empty)
                self._sidebar_list.setFocus()  # Done typing: keys back to navigation
            # Dim the game list selection when focus leaves LIST
            self._sidebar.set_sidebar_focused(zone == SidebarZone.LIST)

    # --- input dispatch ---

    def _on_action(self, action: GamepadAction):
        if self._suspended:
            return
        input_mode.use_keys()  # (Shows the focus, hides the pointer and the hover)
        log.debug("action: %s  panel=%s  zone=%s  scrolling=%s",
                  action.name, self._panel.name, self._sidebar_zone.name, self._scrolling)

        # A dialog taking navigation actions (e.g. Change Art) gets them all
        dialog = self._nav_dialog()
        if dialog is not None:
            self._stop_scroll_to_end()
            dialog.handle_nav_action(action)
            return

        # Any other input stops the scroll to the top / bottom (its own direction keeps it going)
        scrolling_to = {-1: GamepadAction.UP, 1: GamepadAction.DOWN}.get(self._to_end_direction)
        if action != scrolling_to:
            self._stop_scroll_to_end()
        if action != {-1: GamepadAction.UP, 1: GamepadAction.DOWN}.get(self._platforms_direction):
            self._stop_platforms_to_end()

        self._double = False
        if action in (GamepadAction.UP, GamepadAction.DOWN, GamepadAction.LEFT, GamepadAction.RIGHT):
            if self._released:
                now = self._tap_clock.elapsed()
                last = self._last_tap
                self._double = last is not None and last[0] == action and now - last[1] <= DOUBLE_TAP_MS
                self._last_tap = None if self._double else (action, now)  # (A third tap starts a new pair)
            self._released = False

        _dispatch = {
            GamepadAction.UP:         self._nav_up,
            GamepadAction.DOWN:       self._nav_down,
            GamepadAction.LEFT:       self._nav_left,
            GamepadAction.RIGHT:      self._nav_right,
            GamepadAction.SELECT:     self._on_select,
            GamepadAction.BACK:       self._on_back,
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
            if self._double and lst and lst.currentRow() > 0:
                self._scroll_to_end(-1)
            elif lst is not None and lst.currentRow() <= 0:  # (An empty list too)
                # At top of list — move to the filter dropdown
                self._set_sidebar_zone(SidebarZone.FILTER)
            else:
                self._scroll_sidebar(-1)
        elif self._sidebar_zone == SidebarZone.FILTER:
            if not (self._sidebar and self._sidebar.filter_bar.move(-1, 0)):
                self._set_sidebar_zone(SidebarZone.SEARCH)
        elif self._sidebar_zone == SidebarZone.PLATFORMS and self._sidebar:
            bar = self._sidebar.platform_bar
            self._platforms_to_end(-1) if self._double else bar.move(-1, 0)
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
            if not (self._sidebar and self._sidebar.filter_bar.move(1, 0)):
                self._enter_list()
        elif self._sidebar_zone == SidebarZone.PLATFORMS:
            if self._sidebar:
                bar = self._sidebar.platform_bar
                self._platforms_to_end(1) if self._double else bar.move(1, 0)
        elif self._double and self._sidebar_list and self._sidebar_list.currentRow() < self._sidebar_list.count() - 1:
            self._scroll_to_end(1)
        else:
            self._scroll_sidebar(1)

    def _scroll_sidebar(self, delta: int, auto: bool = False):
        lst = self._sidebar_list
        if not lst or lst.count() == 0:
            return
        if not auto:
            self._stop_scroll_to_end()  # Up/Down during the scroll to the top takes over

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
        self._released = True
        if self._to_end_timer.isActive():
            return  # Letting go: the scroll to the top / bottom keeps going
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
            if self._sidebar_zone == SidebarZone.FILTER and self._sidebar:
                self._sidebar.filter_bar.activate()
            elif self._sidebar_zone == SidebarZone.PLATFORMS and self._sidebar:
                bar = self._sidebar.platform_bar
                bar.activate()
                if bar.platform is not None and self._sidebar_list and self._sidebar_list.count():
                    self._into_list()  # On to its games (none, or the platform let go: stay)
            elif self._sidebar_zone == SidebarZone.SEARCH and self._sidebar:
                box = self._sidebar.search_box
                if box.hasFocus():
                    self._enter_list()  # Enter: done typing, on to the results
                else:
                    box.setFocus()  # Start typing
                    box.selectAll()
            elif self._search_has_focus():
                self._sidebar_list.setFocus()  # Clicked into the search box: Enter finishes typing
            elif self._sidebar_zone == SidebarZone.LIST:
                self.set_focus(FocusPanel.DETAIL)  # On to the game's page (as Right)
        elif self._panel == FocusPanel.DETAIL and self._detail:
            place = self._sidebar.place if self._sidebar else None
            self._detail.activate_focused()
            if self._sidebar and self._sidebar.place not in (None, place) and self._sidebar.listed_ids():
                self._detail.storage_panel.unselect()
                self.set_focus(FocusPanel.SIDEBAR)  # A storage row opened: on to its games
                self._into_list()

    def _enter_list(self):
        """Down into the game list from the filter (or Enter from the search box): on its first game, shown."""
        lst = self._sidebar_list
        self._set_sidebar_zone(SidebarZone.LIST)
        if lst is None or lst.count() == 0:
            return
        lst.scrollToTop()
        if lst.currentRow() != 0:
            lst.setCurrentRow(0)
            lst.itemClicked.emit(lst.item(0))  # Its page

    def _into_list(self):
        """The game list, on the game shown if it's in it, else on its first game (shown)."""
        lst = self._sidebar_list
        self._set_sidebar_zone(SidebarZone.LIST)
        current = self._sidebar.current_game()
        if current is not None and current.id in self._sidebar.listed_ids():
            self._sidebar.select_game(current)
            return
        lst.setCurrentRow(0)
        lst.scrollToItem(lst.item(0))
        lst.itemClicked.emit(lst.item(0))  # Its page

    # --- detail navigation ---

    def _nav_left(self):
        if self._panel == FocusPanel.DETAIL:
            if not self._detail:
                return
            from_window = self._detail.window_row_focused()
            if not self._detail.focus_prev_button():
                self.set_focus(FocusPanel.SIDEBAR)
                if from_window:
                    # Window buttons sit in the top-right corner: Left from Minimize goes to the sidebar's
                    # top, the search box
                    self._set_sidebar_zone(SidebarZone.SEARCH)
        elif self._panel == FocusPanel.SIDEBAR and self._sidebar_zone == SidebarZone.LIST:
            self._to_platforms()
        elif self._panel == FocusPanel.SIDEBAR and self._sidebar_zone == SidebarZone.FILTER and self._sidebar:
            if not self._sidebar.filter_bar.move(0, -1):
                self._to_platforms()
        elif self._panel == FocusPanel.SIDEBAR and self._sidebar_zone == SidebarZone.SEARCH:
            self._to_platforms()

    # --- across the sidebar: to what's level with the cursor ---

    def _cursor_height(self) -> float | None:
        """The height of what has the sidebar's focus (in the sidebar), its middle."""
        sidebar, lst = self._sidebar, self._sidebar_list
        zone = self._sidebar_zone
        if zone == SidebarZone.LIST:
            if lst is None or lst.currentItem() is None:
                return None
            middle = lst.visualItemRect(lst.currentItem()).center()
            return lst.viewport().mapTo(sidebar, middle).y()
        if zone == SidebarZone.SEARCH:
            return sidebar.search_box.mapTo(sidebar, sidebar.search_box.rect().center()).y()
        bar = sidebar.filter_bar if zone == SidebarZone.FILTER else sidebar.platform_bar
        y = bar.cursor_height()
        return None if y is None else bar.mapTo(sidebar, QPoint(0, round(y))).y()

    def _to_platforms(self):
        """Left from the game list, the filter or the search box: the platform level with it."""
        if not self._sidebar:
            return
        y = self._cursor_height()
        self._set_sidebar_zone(SidebarZone.PLATFORMS)
        if y is not None:
            bar = self._sidebar.platform_bar
            bar.cursor_to_height(bar.mapFrom(self._sidebar, QPoint(0, round(y))).y())

    def _from_platforms(self):
        """Right from the platforms' column: what's level with its cursor, the search box, the filter's
        line (its first cell) or the game list's row (that game)."""
        sidebar, lst = self._sidebar, self._sidebar_list
        y = self._cursor_height() if sidebar is not None else None
        if sidebar is None or lst is None or y is None:
            self._set_sidebar_zone(SidebarZone.LIST)
            return

        def span(widget: QWidget) -> tuple[int, int]:
            top = widget.mapTo(sidebar, QPoint(0, 0)).y()
            return top, top + widget.height()

        search, filters, games = span(sidebar.search_box), span(sidebar.filter_bar), span(lst)
        if y < (search[1] + filters[0]) / 2:
            self._set_sidebar_zone(SidebarZone.SEARCH)
        elif y < (filters[1] + games[0]) / 2:
            self._set_sidebar_zone(SidebarZone.FILTER)
            bar = sidebar.filter_bar
            bar.cursor_to_height(bar.mapFrom(sidebar, QPoint(0, round(y))).y())
        elif lst.count() == 0:
            # No game listed: the sorting row, its last line's first cell (from the side: not its chosen one)
            self._set_sidebar_zone(SidebarZone.FILTER)
            sidebar.filter_bar.cursor_to_height(sidebar.filter_bar.height())
        else:
            self._set_sidebar_zone(SidebarZone.LIST)
            at = lst.viewport().mapFrom(sidebar, QPoint(0, round(y)))
            index = lst.indexAt(QPoint(1, max(0, at.y())))
            row = index.row() if index.isValid() else lst.count() - 1  # Below the last game: the last
            self._scroll_sidebar(row - lst.currentRow())

    def _scroll_to_end(self, direction: int):
        """Up (-1) or Down (1) twice quickly in the game list: scroll to its first or last game at a
        constant TO_END_ROWS_PER_SEC, or faster so as to take TO_END_MAX_S at most, highlighting the games on the way (like holding Up / Down, just
        faster). The page loads once there."""
        lst = self._sidebar_list
        if not lst or lst.count() == 0:
            return
        if self._to_end_timer.isActive() and self._to_end_direction == direction:
            return  # Already on its way
        self._to_end_from = lst.currentRow()
        self._to_end_direction = direction
        rows = self._to_end_from if direction < 0 else lst.count() - 1 - self._to_end_from
        self._to_end_rate = max(TO_END_ROWS_PER_SEC, rows / TO_END_MAX_S)
        self._to_end_clock.start()
        self._to_end_timer.start()

    def _scroll_to_end_step(self):
        lst = self._sidebar_list
        if not lst:
            self._stop_scroll_to_end()
            return
        travelled = int(self._to_end_clock.elapsed() * self._to_end_rate / 1000)
        if self._to_end_direction < 0:
            end, target = 0, max(0, self._to_end_from - travelled)
        else:
            end = lst.count() - 1
            target = min(end, self._to_end_from + travelled)
        if target != lst.currentRow():
            self._scroll_sidebar(target - lst.currentRow(), auto=True)
        if lst.currentRow() == end:
            self._stop_scroll_to_end()
            self._on_direction_released()  # Arrived: like letting go of Up / Down

    def _platforms_to_end(self, direction: int):
        """Up (-1) / Down (1) twice in the platforms' column: to its first / last platform, a platform at a time
        (PLATFORMS_TO_END_PER_SEC, faster for a way that would take longer than TO_END_MAX_S)."""
        bar = self._sidebar.platform_bar if self._sidebar else None
        if bar is None or bar._cursor is None or not bar._cells:
            return
        steps = bar._cursor if direction < 0 else len(bar._cells) - 1 - bar._cursor
        if steps <= 0 or (self._platforms_timer.isActive() and self._platforms_direction == direction):
            return
        self._platforms_direction = direction
        self._platforms_timer.start(round(1000 / max(PLATFORMS_TO_END_PER_SEC, steps / TO_END_MAX_S)))
        self._platforms_to_end_step()  # (The first step at once)

    def _platforms_to_end_step(self):
        bar = self._sidebar.platform_bar if self._sidebar else None
        if (bar is None or self._sidebar_zone != SidebarZone.PLATFORMS or self._panel != FocusPanel.SIDEBAR
                or not bar.move(self._platforms_direction, 0)):
            self._stop_platforms_to_end()

    def _stop_platforms_to_end(self):
        self._platforms_timer.stop()
        self._platforms_direction = 0

    def _stop_scroll_to_end(self):
        self._to_end_timer.stop()
        self._to_end_direction = 0

    def _nav_right(self):
        if self._panel == FocusPanel.SIDEBAR:
            if self._sidebar_zone == SidebarZone.LIST:
                self.set_focus(FocusPanel.DETAIL)
            elif self._sidebar_zone == SidebarZone.PLATFORMS:
                self._from_platforms()
            elif self._sidebar_zone == SidebarZone.FILTER and self._sidebar and self._sidebar.filter_bar.move(0, 1):
                pass  # The filter's next cell
            elif self._sidebar_zone == SidebarZone.SEARCH:
                # The search box, on top, level with the window buttons in the top-right corner: those
                self.set_focus(FocusPanel.DETAIL)
                if self._detail:
                    self._detail.focus_window_row()
            elif self._sidebar_zone == SidebarZone.FILTER:
                self.set_focus(FocusPanel.DETAIL)  # The filter's last cell: the game's page
        elif self._panel == FocusPanel.DETAIL and self._detail:
            self._detail.focus_next_button()

    def _on_back(self):
        if self._search_has_focus() and self._sidebar.search_box.text():
            self._sidebar.search_box.clear()  # Typing: its text first (still typing); again: every filter
            return
        if self._panel == FocusPanel.DETAIL:
            if self._detail and self._detail.handle_back():
                return  # Gone to Play (the game can be played), or from Play to the storage row it acts on
            self.set_focus(FocusPanel.SIDEBAR)
        elif self._sidebar_zone != SidebarZone.LIST:
            self._set_sidebar_zone(SidebarZone.LIST)
        elif self._search_has_focus():
            self._sidebar_list.setFocus()
        if self._sidebar:
            self._sidebar.clear_filters()  # Every platform and place, nothing searched

    def _search_has_focus(self) -> bool:
        if self._sidebar is None:  # (Not "not self._sidebar_list": an empty list widget is falsy)
            return False
        box = self._sidebar.search_box
        return box.hasFocus() or focus_widget() is box  # (Inside the scaled host hasFocus() can say no)
