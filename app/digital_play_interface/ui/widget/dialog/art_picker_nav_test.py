"""Controller/keyboard navigation in the Change Art dialog."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from library.registry import Game
from ui.input.gamepad import GamepadAction as A


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def dialog(app, monkeypatch):
    from ui.widget.dialog import art_picker
    monkeypatch.setattr(art_picker.ArtTab, "start_fetch", lambda self, title=None: None)
    monkeypatch.setattr(art_picker, "get_alias", lambda _: None)
    game = Game(id=1, title="Game", normalized_title="game", release_date="2000")
    d = art_picker.ArtPickerDialog(game)
    d.show()
    d.activateWindow()
    QApplication.processEvents()
    yield d
    d.close()


def _fill(tab, n):
    from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
    from PyQt6.QtGui import QPixmap
    pixmap = QPixmap(4, 4)
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pixmap.save(buf, "PNG")
    tab._on_art_ready([(f"url{i}", bytes(data)) for i in range(n)], 0, tab.art_type)


def _focused(tab):
    return [i for i, o in enumerate(tab.options) if o._nav_focused]


def test_grid_navigation_and_select(dialog):
    from ui.widget.dialog.art_picker import Nav
    d = dialog
    tab = d.icon_tab  # 4 columns
    d.tabs.setCurrentWidget(tab)
    _fill(tab, 6)
    assert d._nav == Nav.TABS
    d.handle_nav_action(A.DOWN)
    assert d._nav == Nav.GRID and _focused(tab) == [0]
    d.handle_nav_action(A.RIGHT)
    d.handle_nav_action(A.DOWN)
    assert _focused(tab) == [5]
    d.handle_nav_action(A.RIGHT)  # Past the last option: stays
    assert _focused(tab) == [5]
    d.handle_nav_action(A.UP)
    d.handle_nav_action(A.UP)
    assert d._nav == Nav.TABS and _focused(tab) == []
    d.handle_nav_action(A.DOWN)
    d.handle_nav_action(A.SELECT)
    assert tab.selected_url == "url1"
    assert d._nav == Nav.CONFIRM and tab.confirm_btn.property("navFocus")
    d.handle_nav_action(A.RIGHT)
    assert d._nav == Nav.CLOSE


def test_down_from_last_row_skips_disabled_confirm(dialog):
    from ui.widget.dialog.art_picker import Nav
    d = dialog
    _fill(d.hero_tab, 2)  # 2 columns: one row
    d.handle_nav_action(A.DOWN)
    d.handle_nav_action(A.DOWN)
    assert d._nav == Nav.CLOSE


def test_tabs_and_search_row(dialog):
    from ui.widget.dialog.art_picker import Nav
    d = dialog
    d.handle_nav_action(A.RIGHT)
    assert d.tabs.currentIndex() == 1
    d.handle_nav_action(A.SHOULDER_R)
    d.handle_nav_action(A.SHOULDER_R)
    assert d.tabs.currentIndex() == 3  # Grids
    d.handle_nav_action(A.SHOULDER_R)  # Wraps around
    assert d.tabs.currentIndex() == 0
    d.handle_nav_action(A.UP)
    assert d._nav == Nav.SEARCH_INPUT
    d.handle_nav_action(A.SELECT)
    assert d.search_input.hasFocus()
    d.handle_nav_action(A.BACK)  # Stops typing, dialog stays
    assert not d.search_input.hasFocus() and d.isVisible()
    d.handle_nav_action(A.RIGHT)
    assert d._nav == Nav.SEARCH_BTN
    d.handle_nav_action(A.BACK)
    assert not d.isVisible()
