"""Keyboard drives the same navigation as the controller."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QMainWindow, QPushButton, QWidget

from library.registry import Game, link_series
from ui.widget.filter_bar import FILTER_ALPHABETICAL, FILTER_DATE


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ui(app):
    from ui.input.navigation import NavigationManager, FocusPanel
    from ui.widget.detail import GameDetail
    from ui.widget.sidebar import Sidebar

    games = [Game(id=i, title=t, normalized_title=t.lower(), release_date=f"200{i}", follows=f, system="Windows")
             for i, (t, f) in enumerate([("A", ""), ("B", "A"), ("C", "")])]
    link_series(games)

    win = QMainWindow()
    central = QWidget()
    layout = QHBoxLayout(central)
    sidebar, detail = Sidebar(), GameDetail()
    layout.addWidget(sidebar)
    layout.addWidget(detail)
    win.setCentralWidget(central)
    sidebar.set_games(games)
    detail.set_game(games[1])
    detail.set_game_playable(True)

    nav = NavigationManager(win)
    nav._gamepad = None  # Keyboard only
    nav.set_sidebar_list(sidebar.game_list)
    nav.set_sidebar(sidebar)
    nav.set_detail_panel(detail)
    nav.start()
    win.resize(1400, 700)
    win.show()
    win.activateWindow()
    QApplication.setActiveWindow(win) if hasattr(QApplication, "setActiveWindow") else None
    sidebar.game_list.setFocus()
    app.processEvents()
    yield win, nav, sidebar, detail, FocusPanel
    nav.stop()
    win.close()


def _key(win, key):
    QTest.keyClick(QApplication.focusWidget() or win, key)
    QApplication.processEvents()


def _wait_platforms(nav, timeout_ms=3000):
    """Up / Down twice in the platforms' column: until it has arrived (a platform at a time)."""
    waited = 0
    while nav._platforms_timer.isActive() and waited < timeout_ms:
        QTest.qWait(10)
        waited += 10


def test_arrows_move_list_and_into_detail_rows(ui):
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    sidebar.game_list.setCurrentRow(0)
    _key(win, Qt.Key.Key_Down)
    assert sidebar.game_list.currentRow() == 1
    _key(win, Qt.Key.Key_Right)
    assert nav.current_focus == FocusPanel.DETAIL and detail._focused_btn is detail.play_btn
    _key(win, Qt.Key.Key_Right)
    assert detail._focused_btn is detail.change_cover_btn
    _key(win, Qt.Key.Key_Down)
    assert detail._focused_btn is detail.prev_title_btn  # B: only Previous enabled
    _key(win, Qt.Key.Key_Left)
    assert detail._focused_btn is detail.dbox_btn  # The D-BOX button, left of it
    _key(win, Qt.Key.Key_Left)
    assert detail._focused_btn is detail.online_btn  # The wifi button, left of that
    _key(win, Qt.Key.Key_Left)
    assert nav.current_focus == FocusPanel.SIDEBAR
    _key(win, Qt.Key.Key_Right)
    _key(win, Qt.Key.Key_Escape)
    assert nav.current_focus == FocusPanel.SIDEBAR


def test_search_box_keeps_left_right(ui):
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    sidebar.search_box.setFocus()
    QTest.keyClicks(sidebar.search_box, "ab")
    _key(win, Qt.Key.Key_Left)
    assert sidebar.search_box.cursorPosition() == 1
    assert nav.current_focus == FocusPanel.SIDEBAR


def test_right_works_while_empty_search_box_has_focus(ui):
    """At startup Qt focuses the (empty) search box; arrows must still navigate."""
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    sidebar.search_box.clear()
    sidebar.search_box.setFocus()
    _key(win, Qt.Key.Key_Right)
    assert nav.current_focus == FocusPanel.DETAIL


def test_up_twice_quickly_in_the_list_goes_to_the_top_and_down_twice_to_the_bottom(ui):
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    lst = sidebar.game_list
    lst.setFocus()
    lst.setCurrentRow(2)
    loads = []
    nav.set_scroll_settle_callback(lambda: loads.append(lst.currentRow()))
    _key(win, Qt.Key.Key_Up)
    assert lst.currentRow() == 1  # One tap: one game
    _key(win, Qt.Key.Key_Up)
    QTest.qWait(200)
    assert lst.currentRow() == 0 and not nav._to_end_timer.isActive()
    lst.setCurrentRow(0)
    QTest.qWait(400)  # (Not a third tap)
    loads.clear()
    _key(win, Qt.Key.Key_Down)
    _key(win, Qt.Key.Key_Down)
    QTest.qWait(200)
    assert lst.currentRow() == lst.count() - 1
    assert loads[-1] == lst.count() - 1  # The page loaded there
    assert nav.current_focus == FocusPanel.SIDEBAR


def test_two_slow_taps_are_two_steps(ui):
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    lst = sidebar.game_list
    lst.setFocus()
    lst.setCurrentRow(0)
    _key(win, Qt.Key.Key_Down)
    QTest.qWait(400)
    _key(win, Qt.Key.Key_Down)
    assert lst.currentRow() == 2 and not nav._to_end_timer.isActive()


def test_the_scroll_to_an_end_stops_on_other_input(ui):
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    lst = sidebar.game_list
    lst.setFocus()
    lst.setCurrentRow(0)
    QTest.qWait(400)
    nav._scroll_to_end(1)
    _key(win, Qt.Key.Key_Up)
    assert not nav._to_end_timer.isActive()


def test_left_and_right_between_the_list_and_the_platforms_stay_level(ui):
    from ui.input.navigation import SidebarZone
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    platforms = [f"Platform {i}" for i in range(12)]
    sidebar.platform_bar.set_choices(platforms=platforms)
    QApplication.processEvents()
    bar, lst = sidebar.platform_bar, sidebar.game_list
    nav.set_focus(FocusPanel.SIDEBAR)
    nav._set_sidebar_zone(SidebarZone.LIST)
    lst.setFocus()
    lst.setCurrentRow(2)
    _key(win, Qt.Key.Key_Left)
    assert nav._sidebar_zone == SidebarZone.PLATFORMS
    row_y = lst.viewport().mapTo(sidebar, lst.visualItemRect(lst.item(2)).center()).y()
    cell = bar._cells[bar._cursor].rect
    top, bottom = (bar.mapTo(sidebar, QPoint(0, round(y))).y() for y in (cell.top(), cell.bottom()))
    assert top - 3 <= row_y <= bottom + 3  # The platform level with the game
    _key(win, Qt.Key.Key_Right)
    assert nav._sidebar_zone == SidebarZone.LIST and lst.currentRow() == 2  # Back to that game
    # The topmost platform: level with the search box
    _key(win, Qt.Key.Key_Left)
    QTest.qWait(400)
    _key(win, Qt.Key.Key_Up)
    _key(win, Qt.Key.Key_Up)  # Twice: the first platform, a platform at a time
    _wait_platforms(nav)
    assert bar._cursor == 0
    _key(win, Qt.Key.Key_Right)
    assert nav._sidebar_zone == SidebarZone.SEARCH  # The search box, on top
    QTest.qWait(400)
    _key(win, Qt.Key.Key_Left)
    _key(win, Qt.Key.Key_Down)
    _key(win, Qt.Key.Key_Down)  # Twice: the last platform
    _wait_platforms(nav)
    assert bar._cursor == len(platforms) - 1


def test_holding_a_direction_keeps_the_page_until_release(ui):
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    loads = []
    nav.set_scroll_settle_callback(lambda: loads.append(sidebar.game_list.currentRow()))
    lst = sidebar.game_list
    lst.setFocus()
    lst.setCurrentRow(0)
    QTest.keyPress(lst, Qt.Key.Key_Down)  # Held
    assert lst.currentRow() == 1
    QTest.qWait(250)
    assert lst.currentRow() == 1  # Still one step before the first repeat (0.3 s)
    QTest.qWait(100)
    assert lst.currentRow() == 2  # Then it keeps going
    QTest.qWait(600)
    assert loads == []  # Page stays on the starting game while held
    QTest.keyRelease(lst, Qt.Key.Key_Down)
    assert loads == [2]


def test_search_box_reachable_with_arrows(ui):
    from ui.input.navigation import SidebarZone
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    lst = sidebar.game_list
    lst.setFocus()
    lst.setCurrentRow(0)
    _key(win, Qt.Key.Key_Up)
    assert nav._sidebar_zone == SidebarZone.FILTER
    for _ in range(10):  # Up the filter's lines, then out of it
        _key(win, Qt.Key.Key_Up)
        if nav._sidebar_zone != SidebarZone.FILTER:
            break
    assert nav._sidebar_zone == SidebarZone.SEARCH
    _key(win, Qt.Key.Key_Return)  # Start typing
    assert sidebar.search_box.hasFocus()
    QTest.keyClicks(sidebar.search_box, "b")
    assert sidebar.search_box.text() == "b"
    assert sidebar.game_list.count() == 1  # Filtered
    _key(win, Qt.Key.Key_Left)  # Text key: moves the cursor, doesn't navigate
    assert nav._sidebar_zone == SidebarZone.SEARCH
    _key(win, Qt.Key.Key_Return)  # Done typing -> results
    assert nav._sidebar_zone == SidebarZone.LIST and lst.hasFocus()
    _key(win, Qt.Key.Key_Right)
    assert nav.current_focus == FocusPanel.DETAIL
    sidebar.search_box.clear()


def test_down_and_escape_leave_the_search_box(ui):
    from ui.input.navigation import SidebarZone
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    nav._set_sidebar_zone(SidebarZone.SEARCH)
    _key(win, Qt.Key.Key_Return)
    assert sidebar.search_box.hasFocus()
    _key(win, Qt.Key.Key_Down)
    assert nav._sidebar_zone == SidebarZone.FILTER and not sidebar.search_box.hasFocus()
    nav._set_sidebar_zone(SidebarZone.SEARCH)
    _key(win, Qt.Key.Key_Return)
    _key(win, Qt.Key.Key_Escape)
    assert nav._sidebar_zone == SidebarZone.LIST and sidebar.game_list.hasFocus()


def test_right_from_search_to_window_buttons_from_the_filter_to_the_page(ui):
    from ui.input.navigation import SidebarZone
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    window_btns = [QPushButton(t, detail) for t in ("min", "max", "close")]
    for b in window_btns:
        detail.add_nav_button(b, "", "")
        b.show()
    sidebar.search_box.clear()
    for zone in (SidebarZone.FILTER, SidebarZone.SEARCH):  # (Minimize last: Left comes back from it)
        nav.set_focus(FocusPanel.SIDEBAR)
        nav._set_sidebar_zone(zone)
        for _ in range(40):  # (The filter: along its line first)
            _key(win, Qt.Key.Key_Right)
            if nav.current_focus == FocusPanel.DETAIL:
                break
        assert nav.current_focus == FocusPanel.DETAIL
        if zone == SidebarZone.SEARCH:
            assert detail._focused_btn is window_btns[0]
        else:
            assert detail._focused_btn in (detail.play_btn, detail.change_cover_btn)  # The page, as from the list
    _key(win, Qt.Key.Key_Left)  # From Minimize: the search box, level with it
    assert nav.current_focus == FocusPanel.SIDEBAR
    assert nav._sidebar_zone == SidebarZone.SEARCH


def test_left_from_the_search_box_into_the_platforms_column_and_back(ui):
    from ui.input.navigation import SidebarZone
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    sidebar.platform_bar.set_choices(platforms=["PlayStation", "PlayStation 2"])
    sidebar.search_box.clear()
    nav.set_focus(FocusPanel.SIDEBAR)
    nav._set_sidebar_zone(SidebarZone.SEARCH)
    _key(win, Qt.Key.Key_Left)
    assert nav._sidebar_zone == SidebarZone.PLATFORMS and sidebar.platform_bar._cursor == 0  # Level with it
    QTest.qWait(400)
    _key(win, Qt.Key.Key_Down)
    _key(win, Qt.Key.Key_Return)
    assert sidebar.platform_bar.platform == "PlayStation 2"
    _key(win, Qt.Key.Key_Return)  # Again: every platform
    assert sidebar.platform_bar.platform is None
    _key(win, Qt.Key.Key_Right)
    assert nav._sidebar_zone != SidebarZone.PLATFORMS  # To what's level with it


def _click(widget, pos=None):
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=pos if pos is not None else widget.rect().center())
    QApplication.processEvents()


def test_a_click_takes_the_controllers_focus_there(ui):
    """One focus: after a click, the d-pad goes on from what was clicked."""
    from ui.input.navigation import SidebarZone
    win, nav, sidebar, detail, FocusPanel = ui
    # An order, while the controller is in the game list: the filter's cursor on it
    cells = sidebar.filter_bar._cells
    last = len(cells) - 1
    _click(sidebar.filter_bar, cells[last].rect.center().toPoint())
    assert nav._sidebar_zone == SidebarZone.FILTER and sidebar.filter_bar._cursor == last
    assert sidebar.filter_bar.order == cells[last].value
    # Change Art, from the filter: the detail panel's focus on it, the filter's cursor gone
    _click(detail.change_cover_btn)
    assert nav.current_focus == FocusPanel.DETAIL and detail._focused_btn is detail.change_cover_btn
    assert nav._sidebar_zone == SidebarZone.LIST and not sidebar.filter_bar._lit
    # The game list: back to the sidebar
    _click(sidebar.game_list.viewport())
    assert nav.current_focus == FocusPanel.SIDEBAR and nav._sidebar_zone == SidebarZone.LIST
    # A platform
    sidebar.platform_bar.set_choices(platforms=["PlayStation", "PlayStation 2"])
    QApplication.processEvents()
    second = sidebar.platform_bar._cells[1]
    _click(sidebar.platform_bar, second.rect.center().toPoint())
    assert nav._sidebar_zone == SidebarZone.PLATFORMS and sidebar.platform_bar._cursor == 1


def test_the_last_input_used_shows_the_other_is_hidden(ui):
    """Keys: the focus drawn, the pointer hidden. The mouse moved: the pointer back, the focus not drawn
    (kept: the next key shows it, where it was)."""
    from PyQt6.QtCore import QPointF
    from PyQt6.QtGui import QMouseEvent
    from ui.input.input_mode import mode
    from ui.theme import SECONDARY_BTN_STYLE, SECONDARY_BTN_STYLE_FOCUSED
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")

    def move_mouse(x):
        at = QPointF(x, 10)
        event = QMouseEvent(QMouseEvent.Type.MouseMove, at, win.mapToGlobal(at), Qt.MouseButton.NoButton,
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(win, event)

    sidebar.game_list.setCurrentRow(0)
    mode.use_mouse()
    _key(win, Qt.Key.Key_Right)
    _key(win, Qt.Key.Key_Right)  # Change Art
    assert mode.keys and QApplication.overrideCursor() is not None
    assert detail.change_cover_btn.styleSheet() == SECONDARY_BTN_STYLE_FOCUSED
    move_mouse(10)
    assert mode.keys  # The first position seen: no move yet
    move_mouse(20)
    assert not mode.keys and QApplication.overrideCursor() is None
    assert detail.change_cover_btn.styleSheet() == SECONDARY_BTN_STYLE
    assert detail._focused_btn is detail.change_cover_btn  # Kept
    _key(win, Qt.Key.Key_Left)  # Shown again, and moved
    assert mode.keys and detail.play_btn is detail._focused_btn
    assert detail.change_cover_btn.styleSheet() == SECONDARY_BTN_STYLE


def test_escape_clears_platform_and_search(ui):
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    sidebar.show_current(sidebar.games[1])
    sidebar.platform_bar.choose("platform", "Windows")
    sidebar.filter_bar.choose("order", FILTER_ALPHABETICAL)
    sidebar.search_box.setText("zzz")
    assert sidebar.game_list.count() == 0
    _key(win, Qt.Key.Key_Escape)
    assert sidebar.platform_bar.platform is None
    assert sidebar.search_box.text() == ""
    assert sidebar.filter_bar.order == FILTER_DATE and not sidebar.filter_bar.reversed  # Back to Date
    assert sidebar.game_list.count() == 3
    assert sidebar.game_list.currentItem().data(Qt.ItemDataRole.UserRole) is sidebar.games[1]


def test_enter_on_a_platform_goes_to_its_games_and_enter_on_a_game_to_its_page(ui):
    from ui.input.navigation import SidebarZone
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    bar = sidebar.platform_bar
    windows = next(i for i, c in enumerate(bar._cells) if c.value == "Windows")
    nav._set_sidebar_zone(SidebarZone.PLATFORMS)
    bar._cursor = windows
    shown = []
    sidebar.game_selected.connect(shown.append)
    _key(win, Qt.Key.Key_Return)  # Chosen: on to its games, the first one shown (none was)
    assert bar.platform == "Windows" and nav._sidebar_zone == SidebarZone.LIST
    assert sidebar.game_list.currentRow() == 0 and shown == [sidebar.game_list.item(0).data(Qt.ItemDataRole.UserRole)]
    _key(win, Qt.Key.Key_Return)  # A game: its page
    assert nav.current_focus == FocusPanel.DETAIL

    nav.set_focus(FocusPanel.SIDEBAR)
    nav._set_sidebar_zone(SidebarZone.PLATFORMS)
    bar._cursor = windows
    _key(win, Qt.Key.Key_Return)  # Let go: every game, the cursor stays on the platforms
    assert bar.platform is None and nav._sidebar_zone == SidebarZone.PLATFORMS
    sidebar.show_current(sidebar.games[2])
    _key(win, Qt.Key.Key_Return)  # Chosen again: the game shown stays the one selected
    assert nav._sidebar_zone == SidebarZone.LIST
    assert sidebar.game_list.currentItem().data(Qt.ItemDataRole.UserRole) is sidebar.games[2]


def test_one_down_from_the_filter_lands_on_the_first_game(ui):
    """An order chosen: the list shows its top, the shown game still selected; Down: its first game, shown."""
    from ui.input.navigation import SidebarZone
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    lst = sidebar.game_list
    sidebar.show_current(sidebar.games[2])
    nav._set_sidebar_zone(SidebarZone.FILTER)
    sidebar.filter_bar.choose("order", "__alphabetical__")
    assert lst.currentItem().data(Qt.ItemDataRole.UserRole) is sidebar.games[2]
    assert lst.verticalScrollBar().value() == 0
    shown = []
    sidebar.game_selected.connect(shown.append)
    _key(win, Qt.Key.Key_Down)
    assert nav._sidebar_zone == SidebarZone.LIST and lst.currentRow() == 0
    assert shown == [lst.item(0).data(Qt.ItemDataRole.UserRole)]


def test_right_from_the_platforms_with_no_game_listed_goes_to_the_filter(ui):
    from ui.input.navigation import SidebarZone
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    sidebar.search_box.setText("no such game")
    assert sidebar.game_list.count() == 0
    sidebar.list_scrollbar.setFocus()
    nav._set_sidebar_zone(SidebarZone.PLATFORMS)
    lst = sidebar.game_list
    y = lst.mapTo(sidebar, QPoint(0, lst.height() // 2)).y()
    nav._cursor_height = lambda: y  # A platform level with the (empty) list
    sidebar.filter_bar.choose("order", "__alphabetical__")  # (Not the first cell)
    _key(win, Qt.Key.Key_Right)
    assert nav._sidebar_zone == SidebarZone.FILTER
    assert sidebar.filter_bar._cursor == 0  # From the side: its first cell, not the chosen one


def test_to_the_top_or_bottom_takes_one_second_at_most(app):
    """Up / Down twice: TO_END_ROWS_PER_SEC, or faster for a way that would take longer than TO_END_MAX_S."""
    from PyQt6.QtWidgets import QListWidget
    from ui.input.navigation import NavigationManager, TO_END_MAX_S, TO_END_ROWS_PER_SEC
    nav = NavigationManager()
    nav._gamepad = None
    lst = QListWidget()
    lst.addItems([str(i) for i in range(1200)])
    nav.set_sidebar_list(lst)
    lst.setCurrentRow(0)
    nav._scroll_to_end(1)  # 1199 rows: in TO_END_MAX_S
    assert nav._to_end_rate == 1199 / TO_END_MAX_S
    nav._stop_scroll_to_end()
    lst.setCurrentRow(1150)
    nav._scroll_to_end(1)  # 49 rows: as before, under a second
    assert nav._to_end_rate == TO_END_ROWS_PER_SEC
    nav._stop_scroll_to_end()
    lst.setCurrentRow(1000)
    nav._scroll_to_end(-1)  # Up: 1000 rows
    assert nav._to_end_rate == 1000 / TO_END_MAX_S
    nav._stop_scroll_to_end()


def test_escape_while_typing_clears_the_text_first_then_the_filters(ui):
    from ui.input.navigation import SidebarZone
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    sidebar.platform_bar.choose("platform", "Windows")
    nav._set_sidebar_zone(SidebarZone.SEARCH)
    _key(win, Qt.Key.Key_Return)  # Typing
    QTest.keyClicks(sidebar.search_box, "ab")  # (No game matches: the list empty)
    _key(win, Qt.Key.Key_Escape)  # The text only: still typing, the platform kept
    assert sidebar.search_box.text() == "" and sidebar.search_box.hasFocus()
    assert sidebar.platform_bar.platform == "Windows"
    _key(win, Qt.Key.Key_Escape)  # Then every filter, back to the list
    assert sidebar.platform_bar.platform is None and nav._sidebar_zone == SidebarZone.LIST
    assert sidebar.game_list.hasFocus()


def test_typing_anywhere_starts_a_new_search(ui):
    from ui.input.navigation import SidebarZone
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    sidebar.search_box.setText("old")
    nav.set_focus(FocusPanel.DETAIL)
    for key in (Qt.Key.Key_B, Qt.Key.Key_C):  # From the game's page: the old text replaced
        _key(win, key)
    assert sidebar.search_box.text() == "bc" and sidebar.search_box.hasFocus()
    assert nav.current_focus == FocusPanel.SIDEBAR and nav._sidebar_zone == SidebarZone.SEARCH
    _key(win, Qt.Key.Key_Return)  # Done typing: the results
    assert nav._sidebar_zone == SidebarZone.LIST
    QTest.keyClick(QApplication.focusWidget() or win, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(QApplication.focusWidget() or win, Qt.Key.Key_Space)
    QApplication.processEvents()
    assert nav._sidebar_zone == SidebarZone.LIST and sidebar.search_box.text() == "bc"  # (No shortcut, no space)
    sidebar.search_box.clear()


def test_an_empty_list_still_leads_up_and_takes_the_keys_back(ui):
    """No game listed (an empty list widget is falsy): Up still goes to the sorting row; leaving the search box
    still gives the keys back to the list."""
    from ui.input.navigation import SidebarZone
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    nav._set_sidebar_zone(SidebarZone.SEARCH)
    _key(win, Qt.Key.Key_Return)
    QTest.keyClicks(sidebar.search_box, "zz")
    assert sidebar.game_list.count() == 0
    _key(win, Qt.Key.Key_Return)  # Done typing: on to the (empty) results
    assert nav._sidebar_zone == SidebarZone.LIST and not sidebar.search_box.hasFocus()
    _key(win, Qt.Key.Key_Up)
    assert nav._sidebar_zone == SidebarZone.FILTER


def test_platforms_twice_down_goes_a_platform_at_a_time_in_one_second_at_most(ui):
    import time
    from ui.input.navigation import SidebarZone, TO_END_MAX_S
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    platforms = [f"P{i}" for i in range(40)]
    bar = sidebar.platform_bar
    bar.set_choices(platforms=platforms)
    nav._set_sidebar_zone(SidebarZone.PLATFORMS)
    bar._cursor = 0
    seen = set()
    start = time.monotonic()
    nav._platforms_to_end(1)
    while nav._platforms_timer.isActive() and time.monotonic() - start < 3:
        QTest.qWait(5)
        seen.add(bar._cursor)
    assert bar._cursor == len(platforms) - 1
    assert len(seen) > 10  # Seen on its way, not a jump
    assert time.monotonic() - start < TO_END_MAX_S + 0.3


def test_enter_twice_on_a_storage_row_goes_to_its_games(ui, tmp_path, monkeypatch):
    import paths
    from play import storage
    from play.storage import Location
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", False)  # (This machine's rows only)
    monkeypatch.setattr(storage, "locations", lambda platform=None: [Location("A", "nvme", tmp_path, tmp_path)])
    monkeypatch.setattr(storage, "platforms", lambda: ["19851120 Windows"])
    panel = detail.storage_panel
    panel.open_requested.connect(sidebar.toggle_place)
    sidebar.place_changed.connect(panel.set_open_place)
    sidebar.set_installed_games({"c": ["nvme"]})
    panel.reload_locations()
    sidebar.show_current(sidebar.games[1])
    nav.set_focus(FocusPanel.DETAIL)
    detail.focus_target(panel)
    detail.set_game_delete("Delete", True, False)  # (What the window says Play does on that row)
    _key(win, Qt.Key.Key_Return)  # The first time: on to Play, which acts on the row
    assert detail._focused_btn is detail.play_btn and panel.selected_row() == 0 and panel.table.open_row == -1
    _key(win, Qt.Key.Key_Escape)  # Back to the row
    assert detail._focused_btn is panel and panel.selected_row() == 0
    _key(win, Qt.Key.Key_Return)  # Again: opened
    assert nav.current_focus == FocusPanel.SIDEBAR and panel.table.open_row == 0 and panel.selected_row() == -1
    assert [sidebar.game_list.item(r).text() for r in range(sidebar.game_list.count())] == ["C"]
    assert sidebar.game_list.currentRow() == 0
    nav.set_focus(FocusPanel.DETAIL)
    detail.focus_target(panel)
    _key(win, Qt.Key.Key_Return)  # Selected anew: on to Play first
    assert detail._focused_btn is detail.play_btn and panel.table.open_row == 0
    _key(win, Qt.Key.Key_Escape)
    _key(win, Qt.Key.Key_Return)  # Again: closed, still on the row
    assert nav.current_focus == FocusPanel.DETAIL and panel.table.open_row == -1 and sidebar.game_list.count() == 3
    _key(win, Qt.Key.Key_Return)  # (Pressed already: opened again)
    nav.set_focus(FocusPanel.SIDEBAR)
    _key(win, Qt.Key.Key_Escape)  # Every place's, as with the other filters
    assert sidebar.place is None and sidebar.game_list.count() == 3


def test_escape_from_the_storage_table_goes_to_the_game_list_at_once(ui, tmp_path, monkeypatch):
    """(The game not playable here; else to Play first: detail_nav_test.)"""
    import paths
    from play import storage
    from play.storage import Location
    from ui.input.navigation import SidebarZone
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", False)  # (This machine's rows only)
    monkeypatch.setattr(storage, "locations", lambda platform=None: [Location("A", "nvme", tmp_path, tmp_path)])
    monkeypatch.setattr(storage, "platforms", lambda: ["19851120 Windows"])
    detail.storage_panel.reload_locations()
    detail.set_game(sidebar.games[1])
    detail.set_game_playable(False)
    sidebar.show_current(sidebar.games[1])
    sidebar.platform_bar.choose("platform", "Windows")
    nav.set_focus(FocusPanel.DETAIL)
    detail.focus_target(detail.storage_panel)
    assert detail.storage_panel.selected_row() == 0
    _key(win, Qt.Key.Key_Escape)
    assert nav.current_focus == FocusPanel.SIDEBAR and nav._sidebar_zone == SidebarZone.LIST
    assert detail.storage_panel.selected_row() == -1
    assert sidebar.platform_bar.platform is None  # The filters cleared, as from anywhere else
    assert sidebar.game_list.currentItem().data(Qt.ItemDataRole.UserRole) is sidebar.games[1]
