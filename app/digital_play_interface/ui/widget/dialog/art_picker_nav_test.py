"""Controller/keyboard navigation in the Change Art dialog."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from pathlib import Path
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
    monkeypatch.setattr(art_picker, "DOWNLOADS_DIR", Path("/nonexistent-downloads"))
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


def test_downloads_images_come_first_and_get_copied(app, monkeypatch, tmp_path):
    from PyQt6.QtGui import QImage, QPixmap
    from ui.widget.dialog import art_picker
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    image = QImage(40, 20, QImage.Format.Format_RGB32)
    image.fill(0xFF3366)
    image.save(str(downloads / "my_logo.png"))
    (downloads / "notes.txt").write_text("not an image")
    monkeypatch.setattr(art_picker, "DOWNLOADS_DIR", downloads)
    monkeypatch.setattr(art_picker, "LOGOS_DIR", tmp_path / "logo")
    monkeypatch.setattr(art_picker.ArtTab, "start_fetch", lambda self, title=None: None)
    monkeypatch.setattr(art_picker, "get_alias", lambda _: None)
    aliases = []
    monkeypatch.setattr(art_picker, "set_alias", lambda *a: aliases.append(a))
    assert art_picker.downloads_images() == [downloads / "my_logo.png"]

    d = art_picker.ArtPickerDialog(Game(id=1, title="Game", normalized_title="game", release_date="2000"))
    worker = art_picker.DownloadsScanThread()
    got = []
    worker.ready.connect(got.append)
    worker.run()  # Synchronously
    d._on_downloads_ready(got[0])
    tab = d.logo_tab
    _fill(tab, 2)  # SteamGridDB results come after
    assert len(tab.options) == 3 and tab.options[0].url.startswith(art_picker.LOCAL_PREFIX)
    picked = []
    d.logo_selected.connect(picked.append)
    tab._on_option_clicked(tab.options[0].url)
    tab._on_confirm()
    copies = list((tmp_path / "logo").iterdir())
    assert len(copies) == 1 and copies[0].read_bytes() == (downloads / "my_logo.png").read_bytes()
    assert picked and isinstance(picked[0], QPixmap) and picked[0].width() == 40
    assert aliases == []  # A Downloads pick isn't a search term
    d.close()
