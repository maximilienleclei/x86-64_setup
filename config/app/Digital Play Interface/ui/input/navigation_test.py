"""Keyboard drives the same navigation as the controller."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QMainWindow, QPushButton, QWidget

from library.registry import Game, link_series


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
    assert detail._focused_btn is detail.online_btn  # The wifi button, left of it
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


def test_left_in_list_jumps_to_top(ui):
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    sidebar.game_list.setFocus()
    sidebar.game_list.setCurrentRow(2)
    loads = []
    nav.set_scroll_settle_callback(lambda: loads.append(sidebar.game_list.currentRow()))
    _key(win, Qt.Key.Key_Left)
    QTest.qWait(200)
    assert sidebar.game_list.currentRow() == 0  # 2 rows at 180 rows/s: there almost at once
    assert not nav._to_top_timer.isActive()
    assert loads == [0]  # Page loaded once, at the top
    assert nav.current_focus == FocusPanel.SIDEBAR


def test_scroll_to_top_stops_on_other_input(ui):
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    sidebar.game_list.setFocus()
    sidebar.game_list.setCurrentRow(2)
    _key(win, Qt.Key.Key_Left)
    _key(win, Qt.Key.Key_Down)
    assert not nav._to_top_timer.isActive()
    assert sidebar.game_list.currentRow() == 2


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


def test_right_from_search_or_filter_to_window_buttons_and_back(ui):
    from ui.input.navigation import SidebarZone
    win, nav, sidebar, detail, FocusPanel = ui
    if QApplication.activeWindow() is not win:
        pytest.skip("platform can't activate windows")
    window_btns = [QPushButton(t, detail) for t in ("min", "max", "close")]
    for b in window_btns:
        detail.add_nav_button(b, "", "")
        b.show()
    sidebar.search_box.clear()
    for zone in (SidebarZone.SEARCH, SidebarZone.FILTER):
        nav.set_focus(FocusPanel.SIDEBAR)
        nav._set_sidebar_zone(zone)
        for _ in range(40):  # (The filter: along its line first)
            _key(win, Qt.Key.Key_Right)
            if nav.current_focus == FocusPanel.DETAIL:
                break
        assert nav.current_focus == FocusPanel.DETAIL
        assert detail._focused_btn is window_btns[0]
    _key(win, Qt.Key.Key_Left)  # From Minimize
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
    assert nav._sidebar_zone == SidebarZone.PLATFORMS
    _key(win, Qt.Key.Key_Down)
    _key(win, Qt.Key.Key_Return)
    assert sidebar.platform_bar.platform == "PlayStation 2"
    _key(win, Qt.Key.Key_Return)  # Again: every platform
    assert sidebar.platform_bar.platform is None
    _key(win, Qt.Key.Key_Right)
    assert nav._sidebar_zone == SidebarZone.LIST


def _click(widget, pos=None):
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=pos if pos is not None else widget.rect().center())
    QApplication.processEvents()


def test_a_click_takes_the_controllers_focus_there(ui):
    """One focus: after a click, the d-pad goes on from what was clicked."""
    from ui.input.navigation import SidebarZone
    win, nav, sidebar, detail, FocusPanel = ui
    sidebar.filter_bar.set_choices(sources=["steamdb", "backloggd"])
    QApplication.processEvents()
    # A source, while the controller is in the game list: the filter's cursor on it
    cells = sidebar.filter_bar._cells
    last = max(i for i, c in enumerate(cells) if c.kind == "source")
    _click(sidebar.filter_bar, cells[last].rect.center().toPoint())
    assert nav._sidebar_zone == SidebarZone.FILTER and sidebar.filter_bar._cursor == last
    assert sidebar.filter_bar.source == cells[last].value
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
