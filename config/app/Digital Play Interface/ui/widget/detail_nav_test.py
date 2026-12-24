"""Controller navigation between the detail panel's button rows."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QPushButton

from library.registry import Game, link_series


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _games():
    first = Game(id=1, title="A", normalized_title="a", release_date="2000", system="Windows")
    middle = Game(id=2, title="B", normalized_title="b", release_date="2001", system="Windows", follows="A")
    last = Game(id=3, title="C", normalized_title="c", release_date="2002", system="Windows", follows="B")
    alone = Game(id=4, title="D", normalized_title="d", release_date="2003", system="Windows")
    link_series([first, middle, last, alone])
    return first, middle, last, alone


@pytest.fixture
def detail(app):
    from ui.widget.detail import GameDetail
    d = GameDetail()
    d.window_btns = [QPushButton(t, d) for t in ("min", "max", "close")]
    for b in d.window_btns:
        d.add_nav_button(b, "", "")
    d.resize(1400, 700)
    d.show()
    yield d
    # Closed and deleted now: a window left open is repainted by a later test's processEvents()
    # after the garbage collector has freed its Python half, and Qt aborts.
    d.close()
    d.deleteLater()
    QApplication.processEvents()


def _start(d, game, playable=True):
    d.set_game(game)
    d.set_game_playable(playable)
    d.reset_button_focus()


def test_up_from_main_row_goes_to_minimize_and_down_to_change_art(detail):
    d = detail
    _with_tables(d)
    for btn in (d.play_btn, d.change_cover_btn):
        d._set_focus_button(btn)
        d.focus_up()
        assert d._focused_btn is d.window_btns[0]
    for btn in d.window_btns:
        d._set_focus_button(btn)
        d.focus_down()
        assert d._focused_btn is d.change_cover_btn  # The rank table isn't focusable


def test_down_from_window_without_rankings_goes_to_change_art(detail):
    d = detail
    _with_tables(d, ranked=False)
    d._set_focus_button(d.window_btns[1])
    d.focus_down()
    assert d._focused_btn is d.change_cover_btn


def test_down_into_series_row_prefers_and_skips_greyed(detail):
    d = detail
    first, middle, last, alone = _games()
    _start(d, middle)  # both enabled
    d._set_focus_button(d.play_btn); d.focus_down(); assert d._focused_btn is d.online_btn  # Under Play
    d._set_focus_button(d.change_cover_btn); d.focus_down(); assert d._focused_btn is d.next_title_btn
    _start(d, first)  # only next
    d._set_focus_button(d.play_btn); d.focus_down(); assert d._focused_btn is d.online_btn
    d._set_focus_button(d.change_cover_btn); d.focus_down(); assert d._focused_btn is d.next_title_btn
    _start(d, alone)  # no titles: the D-BOX button (the nearer)
    d._set_focus_button(d.change_cover_btn); d.focus_down(); assert d._focused_btn is d.dbox_btn
    _start(d, last)  # only previous
    d._set_focus_button(d.change_cover_btn); d.focus_down(); assert d._focused_btn is d.prev_title_btn


def test_up_from_series_row(detail):
    d = detail
    _start(d, _games()[1])
    d._set_focus_button(d.prev_title_btn); d.focus_up(); assert d._focused_btn is d.play_btn
    d._set_focus_button(d.next_title_btn); d.focus_up(); assert d._focused_btn is d.change_cover_btn


def test_left_edges_return_false_for_game_list(detail):
    d = detail
    _start(d, _games()[1])
    d._set_focus_button(d.play_btn); assert d.focus_prev_button() is False
    d._set_focus_button(d.prev_title_btn); assert d.focus_prev_button() is True
    assert d._focused_btn is d.dbox_btn
    assert d.focus_prev_button() is True and d._focused_btn is d.online_btn
    assert d.focus_prev_button() is False
    d._set_focus_button(d.next_title_btn); assert d.focus_prev_button() is True
    assert d._focused_btn is d.prev_title_btn
    d._set_focus_button(d.window_btns[0]); assert d.focus_prev_button() is False  # -> game list


def test_no_series_down_does_nothing(detail):
    d = detail
    # Web Browser game (no storage panel below either); others: see test_down_from_main_row_without_series_goes_to_storage
    _start(d, Game(id=11, title="E", normalized_title="e", system="Web Browser", source="https://e.example"))
    d._set_focus_button(d.dbox_btn)
    assert d.focus_down() is False
    assert d._focused_btn is d.dbox_btn
    _start(d, _games()[3])  # Windows, no titles: the D-BOX button, then the storage panel
    d._set_focus_button(d.change_cover_btn)
    d.focus_down()
    assert d._focused_btn is d.dbox_btn
    d.focus_down()
    assert d._focused_btn is d.storage_panel


def test_greyed_out_play_is_skipped(detail):
    d = detail
    _start(d, _games()[1], playable=False)
    assert d._focused_btn is d.change_cover_btn  # Entering the panel lands on Change Art
    assert d.focus_prev_button() is False  # Left from it (Play greyed out) -> game list
    d._set_focus_button(d.prev_title_btn)
    d.focus_up()
    assert d._focused_btn is d.change_cover_btn  # Up from Previous Title skips Play


def test_focus_leaves_play_when_it_greys_out(detail):
    d = detail
    _start(d, _games()[1])
    assert d._focused_btn is d.play_btn
    d.set_game_playable(False)
    assert d._focused_btn is d.change_cover_btn


def test_focus_leaves_greyed_series_button_after_jump(detail):
    d = detail
    first, middle, last, _ = _games()
    _start(d, middle)
    d._set_focus_button(d.next_title_btn)
    d.set_game(last)  # Next Title now greyed
    assert d._focused_btn is d.prev_title_btn


def test_hovering_play_animates_like_focus(detail):
    from PyQt6.QtCore import QEvent, QPointF
    from PyQt6.QtGui import QEnterEvent
    d = detail
    d.set_game(_games()[1])
    d.set_game_playable(True)
    d.clear_button_focus()  # Controller/keyboard not on the panel
    pos = QPointF(5, 5)
    QApplication.sendEvent(d.play_btn, QEnterEvent(pos, pos, pos))
    assert d._play_glow.active
    QApplication.sendEvent(d.play_btn, QEvent(QEvent.Type.Leave))
    assert not d._play_glow.active
    d.set_game_playable(False)
    QApplication.sendEvent(d.play_btn, QEnterEvent(pos, pos, pos))
    assert not d._play_glow.active  # Greyed out: no animation


def _with_tables(d, history_rows=30, ranked=True):
    from library.registry import Ranking
    game = Game(id=9, title="R", normalized_title="r", release_date="2000", system="Windows",
                rankings=[Ranking(f"s{i}", i + 1) for i in range(25)] if ranked else [])
    d.set_game(game)
    d.set_game_playable(True)
    d.backup_section.set_history([("2026-01-01T10:00:00", "Synced", "desktop")] * history_rows)
    d.resize(1400, 400)
    QApplication.processEvents()
    d.reset_button_focus()
    return game


def test_main_row_is_play_and_change_art(detail):
    d = detail
    game = Game(id=5, title="E", normalized_title="e", release_date="1986", system="Mesen")
    d.set_game(game)
    d.set_game_playable(True)
    d.reset_button_focus()
    assert d._focused_btn is d.play_btn and not hasattr(d, "setup_btn")
    assert d.focus_next_button() is True and d._focused_btn is d.change_cover_btn
    assert d.focus_next_button() is True and d._focused_btn is d.window_btns[0]  # On to Minimize
    d._set_focus_button(d.change_cover_btn)
    d.set_game_playable(False)  # Not installed
    assert d._focused_btn is d.change_cover_btn
    d.reset_button_focus()
    assert d._focused_btn is d.change_cover_btn


def test_tables_are_never_focused(detail):
    """Backup and rank tables are information only: Right from a row's end, or from the storage panel (Play
    greyed out), goes past them to Minimize; from Close, nowhere."""
    d = detail
    _with_tables(d)
    _start(d, _games()[1], playable=False)
    for btn in (d.change_cover_btn, d.next_title_btn, d.storage_panel):
        d._set_focus_button(btn)
        assert d.focus_next_button() is True and d._focused_btn is d.window_btns[0]
    d._set_focus_button(d.window_btns[-1])
    assert d.focus_next_button() is False and d._focused_btn is d.window_btns[-1]


def test_backup_table_fills_and_shows_blank_row(detail):
    d = detail
    _start(d, _games()[3])
    d.backup_section.set_history([])
    assert d.backup_section.rowCount() == 1 and not d.backup_section.has_content()  # One blank row
    d.backup_section.set_history([("2026-01-01T10:00:00", "Synced", "desktop")] * 40)
    assert d.backup_section.rowCount() == d.backup_section.MAX_ROWS  # The latest ones
    assert d.backup_section.verticalScrollBar().maximum() == 0  # Never scrolls


def test_tables_never_light_up(detail):
    from PyQt6.QtCore import QEvent, QPointF
    from PyQt6.QtGui import QEnterEvent
    from ui.widget.info_table import LIT
    d = detail
    _with_tables(d)
    pos = QPointF(5, 5)
    for t in (d.rankings_table, d.backup_section):  # Information only
        QApplication.sendEvent(t, QEnterEvent(pos, pos, pos))
        assert not t.lit and LIT[0] not in t.styleSheet()
        QApplication.sendEvent(t, QEvent(QEvent.Type.Leave))


def test_sync_status_is_the_backup_table_border(detail):
    from save.proton_drive import SyncStatus
    d = detail
    border = d.backup_section.sync_border
    d.set_sync_status(SyncStatus.OFFLINE)
    assert border.color() is None  # Not running: no border
    d.set_sync_status(SyncStatus.OK)
    assert border.color().name() == "#2e7d32"
    assert d.backup_section.viewport().toolTip() == "Proton Drive: Synced"
    assert border.geometry() == d.backup_section.rect()


def test_down_from_series_row_goes_to_storage_and_back_up(detail):
    d = detail
    _, middle, _, _ = _games()
    _start(d, middle)
    assert d.storage_panel.is_active()
    d._set_focus_button(d.next_title_btn)
    d.focus_down()
    assert d._focused_btn is d.storage_panel
    d.storage_panel._select(0)
    d.focus_up()  # Top row: back up to the series row (its first button: the wifi one)
    assert d._focused_btn is d.online_btn


def test_down_from_main_row_without_series_goes_to_storage(detail):
    d = detail
    _, _, _, alone = _games()
    _start(d, alone)
    d._set_focus_button(d.change_cover_btn)
    d.focus_down()
    assert d._focused_btn is d.dbox_btn  # The series row's nearest button
    d.focus_down()
    assert d._focused_btn is d.storage_panel
    assert not d.focus_prev_button()  # Left from the rows: back to the game list


def test_windows_only_game_greys_out_play(detail):
    d = detail
    game = Game(id=9, title="Rust", normalized_title="rust", system="Windows", source="Windows Steam (252490)")
    d.set_game(game)
    d.set_game_playable(False)
    d.reset_button_focus()
    assert not d.play_btn.isEnabled()
    assert d._focused_btn is d.change_cover_btn
    assert d.storage_panel.is_active()  # Downloading / deleting still possible


def test_play_says_it_reboots_into_windows(detail):
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QFontDatabase
    from PyQt6.QtTest import QTest

    from play import other_system
    d = detail
    game = Game(id=9, title="Rust", normalized_title="rust", system="Windows", source="Windows Steam (252490)")
    d.set_game(game)
    label = d.restart_label
    d.play_btn.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))  # As the interface's (Hack)
    d.set_game_playable(True, restart=other_system.WINDOWS)
    assert label.isVisible() and d.play_btn.text() == "" and d.play_btn.icon().isNull()  # The label is its
    assert label.size() == d.play_btn.size() and label.needed_width() <= d.play_btn.width()
    pressed = []
    d.play_btn.clicked.connect(lambda: pressed.append(1))
    QTest.mouseClick(d.childAt(label.mapTo(d, label.rect().center())), Qt.MouseButton.LeftButton)
    assert pressed  # The mouse goes through it
    d.set_game_playable(True, restart=other_system.EAC)
    assert not label.isVisible() and d.play_btn.text() == "Play" and not d.play_btn.icon().isNull()
    d.set_game_playable(True, restart=other_system.WINDOWS)
    d.set_game_playable(False)  # The USB SSD unplugged
    assert not label.isVisible() and d.play_btn.text() == "Play" and not d.play_btn.icon().isNull()
    d.set_game_playable(True, restart=other_system.WINDOWS)
    d.set_game_delete("Delete", True, False)
    assert not label.isVisible() and d.play_btn.text() == "Delete"


def test_emulated_game_has_storage(detail, monkeypatch):
    from play import storage
    monkeypatch.setattr(storage, "platforms", lambda: ["19901121 Super Famicom"])
    d = detail
    d.storage_panel.reload_locations()
    game = Game(id=10, title="Zelda", normalized_title="zelda", system="Snes9x")
    _start(d, game)
    assert d.storage_panel.is_active()
    assert d.storage_panel._platform == "19901121 Super Famicom"


def test_web_game_has_no_storage(detail):
    d = detail
    game = Game(id=12, title="W", normalized_title="w", system="Web Browser", source="https://w.example")
    _start(d, game)
    assert not d.storage_panel.is_active()
    d._set_focus_button(d.change_cover_btn)
    assert d.focus_down() and d._focused_btn is d.dbox_btn  # (Every game's D-BOX button)
    assert not d.focus_down()  # No storage panel under it


def test_main_buttons_share_the_span(detail):
    """Play (with room for Download's three sources and its size) and Change Art (the rest, at least what it
    needs) span what the rows below span, and no more than their contents need."""
    from ui.widget.detail import BUTTON_SPACING
    from ui.widget.download_label import download_width
    from ui.widget.storage_panel import StoragePanel
    d = detail
    assert d.play_btn.width() >= download_width(d.play_btn)
    assert d.change_cover_btn.width() == d.change_cover_btn.sizeHint().width()  # As narrow as it can be
    assert d.play_btn.width() + BUTTON_SPACING + d.change_cover_btn.width() == d._span
    assert 0 <= d._span - max(download_width(d.play_btn) + BUTTON_SPACING + d.change_cover_btn.sizeHint().width(),
                          d.online_btn.width() + d.proton_btn.width() + d.dbox_btn.width() + 4 * BUTTON_SPACING
                          + 2 * max(d.prev_title_btn.sizeHint().width(), d.next_title_btn.sizeHint().width()),
                          StoragePanel.needed_width()) < 6  # (Rounded up: the buttons below exactly as wide)
    assert d.prev_title_btn.width() == d.next_title_btn.width()
    assert d.online_btn.width() + d.proton_btn.width() + d.dbox_btn.width() + 4 * BUTTON_SPACING + 2 * d.prev_title_btn.width() == d._span
    d.set_game_playable(True, install=True, source="proton", size=33_554_432)
    label = d.download_label
    from PyQt6.QtGui import QFontDatabase
    d.play_btn.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))  # As the interface's (Hack)
    size_x, _, room, right, _ = label._layout()
    assert room.left() == 0 and right < size_x  # The sources on the left, the size apart, on the right


def test_wifi_button_online_per_game(detail, monkeypatch):
    """Under Play on the left of Previous Title, on every page; usable for Windows
    games only; a press says which game goes online."""
    online = {"b"}
    monkeypatch.setattr("play.online.is_online", lambda title: title in online)
    d = detail
    changes = []
    d.online_changed.connect(lambda game, on: changes.append((game.normalized_title, on)))
    _start(d, _games()[1])
    assert d.online_btn.isVisible() and d.online_btn.isChecked()
    _start(d, _games()[0])
    assert d.online_btn.isVisible() and not d.online_btn.isChecked()  # Offline by default
    d._set_focus_button(d.play_btn)
    d.focus_down()
    assert d._focused_btn is d.online_btn
    d.activate_focused()
    assert changes == [("a", True)] and d.online_btn.isChecked()
    d.focus_next_button()
    assert d._focused_btn is d.dbox_btn
    d.focus_next_button()
    assert d._focused_btn is d.next_title_btn  # (A has no previous title)
    d._set_focus_button(d.online_btn)
    d.focus_up()
    assert d._focused_btn is d.play_btn
    assert d.online_btn.width() == d.online_btn.height() < d.prev_title_btn.width()
    from ui.widget.detail import BUTTON_SPACING
    titles = d.prev_title_btn.width() + BUTTON_SPACING + d.next_title_btn.width()
    assert d.online_btn.width() + d.proton_btn.width() + d.dbox_btn.width() + 3 * BUTTON_SPACING + titles == d._span
    online.add("f")  # Even if listed, an emulated game plays offline
    _start(d, Game(id=12, title="F", normalized_title="f", system="Super Nintendo Entertainment System"))
    assert d.online_btn.isVisible() and not d.online_btn.isEnabled() and not d.online_btn.isChecked()
    assert d.online_btn.toolTip() == ""
    assert d.online_btn.width() + d.proton_btn.width() + d.dbox_btn.width() + 3 * BUTTON_SPACING + titles == d._span  # Same row as Windows games'
    d._set_focus_button(d.play_btn)
    d.focus_down()
    assert d._focused_btn is not d.online_btn  # Greyed out: skipped


def test_download_is_a_button_per_source_then_cancel_then_play(detail):
    """A game that is nowhere: a blue button per source (a logo, or a place's dot), the size apart; one
    pressed: they merge into Cancel (filled as the job goes); the game there: Play."""
    d = detail
    first = _games()[0]
    _start(d, first)
    played, chosen, cancelled = [], [], []
    d.play_requested.connect(played.append)
    d.download_chosen.connect(lambda game, i: chosen.append((game, i)))
    d.download_cancel.connect(cancelled.append)
    label = d.download_label
    d.set_game_playable(True, install=True, size=12_000_000_000, sources=[("steam", ""), ("copy", "#c83232")])
    assert label.isVisible() and label.count() == 2 and d.play_btn.isEnabled()
    from ui.theme import DOWNLOAD_HOST_STYLE
    d._set_focus_button(d.play_btn)
    assert d.play_btn.styleSheet() == DOWNLOAD_HOST_STYLE and not d._play_glow.active  # Its buttons are the label's
    rects = label._rects()
    assert abs(rects[0].width() - rects[1].width()) < 0.01 and rects[1].right() < label._layout()[0]
    d.play_btn.click()  # Enter / A: the source the focus is on
    assert chosen == [(first, 0)]
    assert d.focus_next_button() and d._focused_btn is d.play_btn  # Right: the next source, still Play's
    d.activate_focused()
    assert chosen == [(first, 0), (first, 1)]
    d.focus_next_button()  # Past the last: on to Change Art
    assert d._focused_btn is d.change_cover_btn
    d.set_game_playable(False, install=True, sources=[("steam", "")], job=0.45)  # Its download running
    assert label.count() == 1 and d.play_btn.isEnabled()
    label.activate()
    assert cancelled == [first] and len(chosen) == 2
    d.set_game_playable(False, install=True)  # No place, no source: greyed out
    assert not d.play_btn.isEnabled()
    d.set_game_playable(True)  # There: Play
    assert d.play_btn.text() == "Play" and not label.isVisible()
    d.play_btn.click()
    assert played == [first]


def test_download_shows_where_from_and_its_size(detail):
    d = detail
    _start(d, _games()[0])
    label = d.download_label
    d.set_game_playable(True, install=True, source="proton")
    assert label.isVisible() and d.play_btn.text() == "" and d.play_btn.icon().isNull()  # The label is its
    assert label.text().strip() == "" and d.play_btn.toolTip() == "Download from Proton Drive"
    without = label.text()
    d.set_game_playable(True, install=True, source="proton", size=33_554_432)
    assert label.text() == " 33.6 MB" and d.play_btn.toolTip() == "Download from Proton Drive: 33.6 MB"
    assert len(label.text()) == len(without)  # Same room: nothing moves
    d.set_game_playable(True, install=True, source="steam", size=691_846_347)
    assert label.text() == "691.8 MB" and "Steam" in d.play_btn.toolTip()
    d.set_game_playable(True)
    assert not label.isVisible() and d.play_btn.text() == "Play" and not d.play_btn.icon().isNull()
    assert d.play_btn.toolTip() == ""


def test_ring_spins_where_the_space_of_the_size_will_be(detail):
    d = detail
    _start(d, _games()[0])
    from PyQt6.QtGui import QFontDatabase
    d.play_btn.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))  # As the interface's (Hack)
    label = d.download_label
    d.set_game_playable(True, install=True, source="steam", size_loading=True)
    assert label.spinning() and label.text().strip() == ""
    # Its centre: the middle of the space between the number and the unit, once there
    fm = d.play_btn.fontMetrics()
    x, _, _, _, centre = label._layout()
    from ui.widget.download_label import SIZE_INDENT
    assert x == label.width() - SIZE_INDENT - fm.horizontalAdvance("99999999")  # On the right, up to its edge
    before = fm.horizontalAdvance(" 33.6")
    assert centre.x() == x + before + fm.horizontalAdvance(" ") / 2
    assert centre.y() == d.play_btn.height() / 2
    d.set_game_playable(True, install=True, source="steam", size=691_846_347)
    assert label.text() == "691.8 MB" and not label.spinning()
    assert label._layout()[0] == x  # Nothing moved
    d.set_game_playable(True, install=True, source="steam", size_loading=True)
    d.set_game_playable(True, install=True, source="steam")  # Couldn't be asked: no ring
    assert not label.spinning()


def test_sizes_line_up():
    """Right-aligned in their room, one decimal, two-letter units: the dot and the unit
    always in the same columns."""
    from ui.widget.download_label import SIZE_CHARS as _SIZE_CHARS, button_size as _button_size
    sizes = [5_000, 33_554_432, 617_300_000, 19_500_000_000, 999_960_000, 1_200_000_000_000]
    texts = [f"{_button_size(n):>{_SIZE_CHARS}}" for n in sizes]
    assert [t.strip() for t in texts] == ["5.0 KB", "33.6 MB", "617.3 MB", "19.5 GB", "1.0 GB", "1.2 TB"]
    assert {len(t) for t in texts} == {_SIZE_CHARS}
    assert {t.index(".") for t in texts} == {_SIZE_CHARS - 5} and {t[-2:] for t in texts} <= {"KB", "MB", "GB", "TB"}


def test_download_text_and_logo_share_their_middle(detail):
    """Measured on the drawn button: the logo's middle row is the text's (to half a pixel)."""
    from ui.theme import DARK_THEME
    app = QApplication.instance()
    old = app.styleSheet()
    app.setStyleSheet(DARK_THEME)  # The interface's font (Hack, bold)
    try:
        d = detail
        _start(d, _games()[0])
        for source in ("steam", "proton"):
            d.set_game_playable(True, install=True, source=source, size=33_554_432)
            QApplication.processEvents()
            img = d.play_btn.grab().toImage()
            _, _, logo, word, _ = d.download_label._layout()
            ratio = img.width() / d.play_btn.width()  # (Device pixels)

            def middle(x0, x1):
                ys = [y for y in range(img.height())
                      if any(img.pixelColor(x, y).lightness() > 170 for x in range(int(x0 * ratio), int(x1 * ratio)))]
                return (ys[0] + ys[-1]) / 2
            text_w = d.play_btn.fontMetrics().horizontalAdvance("Download")
            assert abs(middle(logo.left(), logo.right()) - middle(word, word + text_w)) <= 0.5
    finally:
        app.setStyleSheet(old)


def test_play_reads_delete_for_a_row_with_the_game(detail):
    d = detail
    first = _games()[0]
    _start(d, first)
    pressed = []
    d.delete_requested.connect(pressed.append)
    d.set_game_delete("Delete", True, False)
    assert d.play_btn.text() == "Delete" and d.play_btn.isEnabled() and d.play_btn.icon().isNull()
    d._set_focus_button(d.play_btn)
    d.activate_focused()
    assert pressed == [first]
    d.set_game_delete("Confirm", True, True)
    assert d.play_btn.text() == "Confirm"
    d.set_game_playable(True)  # The row unselected: Play again
    assert d.play_btn.text() == "Play" and not d.play_btn.icon().isNull()


def test_proton_button_says_which_build_and_opens_its_list(detail, monkeypatch, tmp_path):
    """Between the wifi and D-BOX buttons: greyed out with one build to choose from, orange once put back, a dot with suggestions."""
    from play import proton
    from play.player_suggestions import Suggestion
    for name in ("GE-Proton11-12-x86_64", "GE-Proton11-19-x86_64"):
        (tmp_path / "builds" / name).mkdir(parents=True)
        (tmp_path / "builds" / name / "proton").touch()
    monkeypatch.setattr("paths.PROTON_VERSIONS", tmp_path / "builds")
    monkeypatch.setattr("play.config.get_config", lambda title: None)
    d = detail
    first, middle, *_ = _games()
    _start(d, middle)
    assert d.online_btn.x() < d.proton_btn.x() < d.dbox_btn.x()
    assert d.proton_btn.size() == d.online_btn.size()
    assert d.proton_btn.isVisible() and not d.proton_btn.isEnabled()
    assert d.proton_btn.toolTip() == "Proton: GE-Proton 11-19"
    proton.record_run(middle.normalized_title, "GE-Proton11-12-x86_64", proton.PROVEN_SECONDS)
    d.refresh_proton()
    assert d.proton_btn.isEnabled() and d.proton_btn.toolTip() == "Proton: GE-Proton 11-19"
    grey = d.proton_btn.icon().pixmap(24).toImage()
    proton.choose(middle.normalized_title, "GE-Proton11-12-x86_64")
    d.refresh_proton()
    assert d.proton_btn.toolTip() == "Proton: GE-Proton 11-12"
    assert d.proton_btn.icon().pixmap(24).toImage() != grey
    proton.choose(middle.normalized_title, None)
    for option, dot in (("PROTON_ENABLE_WAYLAND=1", False), ("-dx11", True)):  # A taste, a repair
        monkeypatch.setattr("play.player_suggestions.suggestions", lambda app, card=None: [Suggestion(9, 50, None, (option,))])
        d.refresh_proton()
        assert (d.proton_btn.icon().pixmap(24).toImage() != grey) == dot
        assert ("players suggest something" in d.proton_btn.toolTip()) == dot
    proton.choose(middle.normalized_title, None, ("-dx11",))  # Taken: no dot
    d.refresh_proton()
    assert d.proton_btn.toolTip() == "Proton: GE-Proton 11-19 -dx11"
    monkeypatch.setattr("play.player_suggestions.suggestions", lambda app, card=None: [])
    asked = []
    d.proton_requested.connect(asked.append)
    d._set_focus_button(d.online_btn)
    d.focus_next_button()
    assert d._focused_btn is d.proton_btn
    d.activate_focused()
    assert asked == [middle]
    d.focus_up()
    assert d._focused_btn is d.play_btn
    d.set_game_playable(True, running=True)
    assert not d.proton_btn.isEnabled()
    d.set_game_playable(True)
    assert d.proton_btn.isEnabled()
    _start(d, first)  # Its own choice: none
    assert not d.proton_btn.isEnabled()
    _start(d, Game(id=12, title="F", normalized_title="f", system="Super Nintendo Entertainment System"))
    assert d.proton_btn.isVisible() and not d.proton_btn.isEnabled() and d.proton_btn.toolTip() == ""


def test_dbox_button_is_one_switch_for_every_game(detail):
    """Right of the wifi button, on every game's page: on / off (nothing else yet), the same for all games."""
    d = detail
    web = Game(id=13, title="W", normalized_title="w", system="Web Browser", source="https://w.example")
    _start(d, _games()[0])
    assert d.dbox_btn.isVisible() and d.dbox_btn.isEnabled() and not d.dbox_btn.isChecked()
    assert d.online_btn.x() < d.dbox_btn.x() < d.prev_title_btn.x()
    off_icon = d.dbox_btn.icon().cacheKey()
    d._set_focus_button(d.dbox_btn)
    d.activate_focused()
    assert d.dbox_btn.isChecked() and d.dbox_btn.toolTip() == "D-BOX: on"
    assert d.dbox_btn.icon().isNull() or d.dbox_btn.icon().cacheKey() != off_icon  # Its logo's colour changed
    for game in (web, _games()[2]):  # Still on on another game's page, a browser's game too
        _start(d, game)
        assert d.dbox_btn.isEnabled() and d.dbox_btn.isChecked()
    d.set_incompatible_games({"r"})  # It doesn't run here: greyed out and off, the state kept for the others
    _start(d, Game(id=14, title="R", normalized_title="r", system="Windows"))
    assert not d.dbox_btn.isEnabled() and not d.dbox_btn.isChecked() and d.dbox_btn.toolTip() == "D-BOX: off"
    assert d.dbox_btn not in d._rows()[2]  # Never focused
    _start(d, _games()[0])
    assert d.dbox_btn.isEnabled() and d.dbox_btn.isChecked()
    d.dbox_btn.click()
    _start(d, _games()[2])
    assert not d.dbox_btn.isChecked()


def test_download_with_only_greyed_out_sources_is_skipped(detail):
    """No place picked yet: Download's sources are greyed out; the d-pad goes past it, the mouse still hovers it."""
    d = detail
    _start(d, _games()[1])
    d.set_game_playable(False, install=True, sources=[("steam", ""), ("copy", "#ff0000")])
    assert d.play_btn.isEnabled()  # (For the mouse)
    d.reset_button_focus()
    assert d._focused_btn is d.change_cover_btn
    assert d.focus_prev_button() is False  # Left from Change Art: back to the game list, not onto Download
    d._set_focus_button(d.prev_title_btn)
    d.focus_up()
    assert d._focused_btn is d.change_cover_btn
    d.set_game_playable(True, install=True, sources=[("steam", ""), ("copy", "#ff0000")])  # A place picked
    d.reset_button_focus()
    assert d._focused_btn is d.play_btn
    d.set_game_playable(False, install=True, sources=[("steam", "")], job=0.5)  # Its job running: Cancel
    assert d._focused_btn is d.play_btn


def test_back_from_play_returns_to_the_storage_row_it_acts_on(detail, tmp_path, monkeypatch):
    """Right from a storage row goes to Play (its Download / Delete there); B from Play: back to that row."""
    import paths
    from play import storage
    from play.storage import Location
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", False)  # (This machine's rows only)
    monkeypatch.setattr(storage, "locations", lambda platform=None: [Location("A", "nvme", tmp_path, tmp_path)])
    monkeypatch.setattr(storage, "platforms", lambda: ["19851120 Windows"])
    d = detail
    d.storage_panel.reload_locations()
    _start(d, _games()[1])
    d._buttons_active = True
    d._set_focus_button(d.storage_panel)  # (Entering it: its first usable row)
    row = d.storage_panel.selected_row()
    assert row >= 0
    assert d.focus_next_button() is True and d._focused_btn is d.play_btn
    assert d.handle_back() is True
    assert d._focused_btn is d.storage_panel and d.storage_panel.selected_row() == row
    d.storage_panel.unselect()  # No row: B from Play goes back to the game list as before
    d._set_focus_button(d.play_btn)
    assert d.handle_back() is False


def test_leaving_the_storage_panel_with_the_d_pad_unselects_its_row(detail, tmp_path, monkeypatch):
    """Up or Left out of it, or Right with Play greyed out: no row selected; Right to Play keeps it (Play acts on it)."""
    import paths
    from play import storage
    from play.storage import Location
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", False)  # (This machine's rows only)
    monkeypatch.setattr(storage, "locations", lambda platform=None: [Location("A", "nvme", tmp_path, tmp_path)])
    monkeypatch.setattr(storage, "platforms", lambda: ["19851120 Windows"])
    d = detail
    d.storage_panel.reload_locations()
    _start(d, _games()[1], playable=False)
    for leave, leaves_to in ((d.focus_up, "series"), (d.focus_next_button, "minimize"),
                             (d.focus_prev_button, "game list")):
        d._buttons_active = True
        d._set_focus_button(d.storage_panel)  # (Entering it: its first usable row)
        assert d.storage_panel.selected_row() == 0
        result = leave()
        assert d.storage_panel.selected_row() == -1, leaves_to
        if leaves_to == "game list":
            assert result is False  # (The navigation then moves to the list)
        else:
            assert d._focused_btn is not d.storage_panel


def test_back_goes_to_play_when_the_game_can_be_played(detail):
    """From anywhere but Play and the window buttons; else (and from Play) back to the game list."""
    d = detail
    _start(d, _games()[1])
    others = (d.change_cover_btn, d.online_btn, d.proton_btn, d.dbox_btn, d.prev_title_btn, d.next_title_btn, d.storage_panel)
    for target in others:
        d.focus_target(target)
        assert d.handle_back() is True and d._focused_btn is d.play_btn
    assert d.handle_back() is False  # From Play: the game list
    for btn in d.window_btns:
        d.focus_target(btn)
        assert d.handle_back() is False
    d.set_game_playable(False)
    for target in others:
        d.focus_target(target)
        assert d.handle_back() is False
    d.set_game_playable(True, install=True, sources=[("steam", "")])  # Download: not playable here
    d.focus_target(d.change_cover_btn)
    assert d.handle_back() is False


def test_a_game_played_online_and_behind_steam_reads_update_and_updates(detail):
    d = detail
    game = _games()[0]
    d.set_game(game)
    played, updated = [], []
    d.play_requested.connect(played.append)
    d.update_requested.connect(updated.append)
    d.set_game_playable(True, update=True)
    assert d.play_btn.text() == "Update" and d.play_btn.isEnabled()
    d._on_play_clicked()
    assert updated == [game] and played == []  # Updated, not started
    d.set_game_playable(True)  # Up to date again: Play
    assert d.play_btn.text() == "Play"
    d._on_play_clicked()
    assert played == [game] and updated == [game]
    d.set_game_playable(True, running=True, update=True)  # Being played: Playing, never Update
    assert d.play_btn.text() == "Playing"


def test_up_from_play_reaches_the_controllers_and_reorders_them(detail):
    d = detail
    _start(d, _games()[3])
    d.set_controllers([(1, "xbox", 30), (2, "playstation", 31)])
    orders = []
    d.controller_bar.order_changed.connect(orders.append)
    d._set_focus_button(d.play_btn)
    d.focus_up()
    assert d._focused_btn is d.controller_bar
    d.activate_focused()  # P1 picked up
    assert d.focus_next_button() and d.controller_bar.order() == [31, 30]
    d.focus_down()  # Picked up: Down does nothing
    assert d._focused_btn is d.controller_bar
    assert d.handle_back() and d.controller_bar.picked() is None and orders == [[31, 30]]  # B puts it down
    assert d.focus_prev_button() and d._focused_btn is d.controller_bar  # (Left stays in the row)
    d.focus_down()
    assert d._focused_btn is d.play_btn
    d.focus_up()
    d.set_controllers([])  # Unplugged: back to Play
    assert d._focused_btn is d.play_btn


def test_up_from_play_without_controllers_is_minimize_as_before(detail):
    d = detail
    _start(d, _games()[3])
    d.set_controllers([])
    d._set_focus_button(d.play_btn)
    d.focus_up()
    assert d._focused_btn is d.window_btns[0]
