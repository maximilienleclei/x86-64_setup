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
    return d


def _start(d, game, playable=True):
    d.set_game(game)
    d.set_game_playable(playable)
    d.reset_button_focus()


def test_up_from_main_row_goes_to_minimize_and_down_to_rank_table(detail):
    d = detail
    _with_tables(d)
    for btn in (d.play_btn, d.setup_btn, d.change_cover_btn):
        d._set_focus_button(btn)
        d.focus_up()
        assert d._focused_btn is d.window_btns[0]
    for btn in d.window_btns:
        d._set_focus_button(btn)
        d.focus_down()
        assert d._focused_btn is d.rankings_table


def test_down_from_window_without_rankings_goes_to_backup_table(detail):
    d = detail
    _with_tables(d, ranked=False)
    d._set_focus_button(d.window_btns[1])
    d.focus_down()
    assert d._focused_btn is d.backup_section
    d.focus_prev_button()
    assert d._focused_btn is d.change_cover_btn


def test_up_at_top_of_table_goes_to_window_buttons(detail):
    d = detail
    _with_tables(d)
    d._set_focus_button(d.rankings_table)  # Never scrolls (rows closer together instead)
    d.focus_up()
    assert d._focused_btn is d.window_btns[-1]  # Close: the rank table is under it
    d._set_focus_button(d.backup_section)
    d.focus_down()
    d.focus_up()  # Scrolls back to the top first
    assert d._focused_btn is d.backup_section
    d.focus_up()
    assert d._focused_btn is d.window_btns[0]


def test_down_into_series_row_prefers_and_skips_greyed(detail):
    d = detail
    first, middle, last, alone = _games()
    _start(d, middle)  # both enabled
    d._set_focus_button(d.play_btn); d.focus_down(); assert d._focused_btn is d.prev_title_btn
    d._set_focus_button(d.setup_btn); d.focus_down(); assert d._focused_btn is d.prev_title_btn
    d._set_focus_button(d.change_cover_btn); d.focus_down(); assert d._focused_btn is d.next_title_btn
    _start(d, first)  # only next
    d._set_focus_button(d.play_btn); d.focus_down(); assert d._focused_btn is d.next_title_btn
    d._set_focus_button(d.setup_btn); d.focus_down(); assert d._focused_btn is d.next_title_btn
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
    d._set_focus_button(d.prev_title_btn); assert d.focus_prev_button() is False
    d._set_focus_button(d.next_title_btn); assert d.focus_prev_button() is True
    assert d._focused_btn is d.prev_title_btn
    d._set_focus_button(d.window_btns[0]); assert d.focus_prev_button() is False  # -> game list
    d.backup_section.set_history([("2026-01-01T10:00:00", "Synced")])
    d._set_focus_button(d.change_cover_btn); assert d.focus_next_button() is True
    assert d._focused_btn is d.backup_section  # Right from the row's end -> backup table


def test_no_series_down_does_nothing(detail):
    d = detail
    # Emulated (no storage panel below either); Windows games: see test_down_from_main_row_without_series_goes_to_storage
    _start(d, Game(id=11, title="E", normalized_title="e", system="bsnes"))
    d._set_focus_button(d.change_cover_btn)
    assert d.focus_down() is False
    assert d._focused_btn is d.change_cover_btn
    _start(d, _games()[3])
    d._set_focus_button(d.setup_btn)
    d.focus_down()
    assert d._focused_btn is d.storage_panel


def test_greyed_out_play_is_skipped(detail):
    d = detail
    _start(d, _games()[1], playable=False)
    assert d._focused_btn is d.setup_btn  # Entering the panel lands on Setup
    assert d.focus_prev_button() is False  # Left from Setup -> game list
    d._set_focus_button(d.prev_title_btn)
    d.focus_up()
    assert d._focused_btn is d.setup_btn  # Up from Previous Title skips Play


def test_focus_leaves_play_when_it_greys_out(detail):
    d = detail
    _start(d, _games()[1])
    assert d._focused_btn is d.play_btn
    d.set_game_playable(False)
    assert d._focused_btn is d.setup_btn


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
    d.backup_section.set_history([("2026-01-01T10:00:00", "Synced")] * history_rows)
    d.resize(1400, 400)
    QApplication.processEvents()
    d.reset_button_focus()
    return game


def test_right_from_row_end_into_backup_then_rank_and_back(detail):
    d = detail
    _with_tables(d)
    d._set_focus_button(d.change_cover_btn)
    assert d.focus_next_button() is True
    assert d._focused_btn is d.backup_section and d.backup_section._focused
    assert d.focus_next_button() is True
    assert d._focused_btn is d.rankings_table
    assert d.focus_next_button() is False  # Rightmost
    d.focus_prev_button()
    assert d._focused_btn is d.backup_section
    d.focus_prev_button()
    assert d._focused_btn is d.change_cover_btn  # Back where we came from
    assert not d.backup_section._focused


def test_right_from_series_row_end_and_back(detail):
    d = detail
    first, middle, last, _ = _games()
    _start(d, middle)
    d.backup_section.set_history([("2026-01-01T10:00:00", "Synced")])
    d._set_focus_button(d.next_title_btn)
    d.focus_next_button()
    assert d._focused_btn is d.backup_section
    d.focus_prev_button()
    assert d._focused_btn is d.next_title_btn


def test_emulated_game_has_no_setup(detail):
    """Setup greyed out (emulated games Play straight away); focus skips it."""
    d = detail
    game = Game(id=5, title="E", normalized_title="e", release_date="1986", system="Mesen")
    d.set_game(game)
    d.set_game_playable(True)
    d.reset_button_focus()
    assert not d.setup_btn.isEnabled() and d._focused_btn is d.play_btn
    assert d.focus_next_button() is True and d._focused_btn is d.change_cover_btn
    d.set_game_playable(False)  # Not installed: neither Play nor Setup
    assert d._focused_btn is d.change_cover_btn
    d.reset_button_focus()
    assert d._focused_btn is d.change_cover_btn


def test_empty_tables_are_skipped(detail):
    """No backup and no rankings: both tables show just their header and can't be focused."""
    d = detail
    _start(d, _games()[3])
    d.backup_section.set_history([])
    assert d.backup_section.rowCount() == 0 and not d.rankings_table.has_content()
    assert d.backup_section.isVisible() and d.rankings_table.isVisible()
    d._set_focus_button(d.change_cover_btn)
    assert d.focus_next_button() is False


def test_up_down_scroll_the_focused_table(detail):
    d = detail
    _with_tables(d)
    d._set_focus_button(d.backup_section)
    bar = d.backup_section.verticalScrollBar()
    assert bar.maximum() > 0
    d.focus_down()
    d.focus_down()
    assert bar.value() == 2 * d.backup_section.rowHeight(0)
    d.focus_up()
    assert bar.value() == d.backup_section.rowHeight(0)
    assert d._focused_btn is d.backup_section  # Scrolling doesn't move focus


def test_no_rankings_skips_rank_table(detail):
    d = detail
    _with_tables(d, ranked=False)
    d._set_focus_button(d.change_cover_btn)
    d.focus_next_button()
    assert d._focused_btn is d.backup_section
    assert d.focus_next_button() is False


def test_tables_light_up_when_focused_or_hovered(detail):
    from PyQt6.QtCore import QEvent, QPointF
    from PyQt6.QtGui import QEnterEvent
    from ui.widget.info_table import LIT
    d = detail
    _with_tables(d)
    t = d.rankings_table
    tinted = lambda: LIT[0] in t.styleSheet()
    assert not t.lit and not tinted()
    pos = QPointF(5, 5)
    QApplication.sendEvent(t, QEnterEvent(pos, pos, pos))
    assert t.lit and tinted()  # Blue tint on hover
    QApplication.sendEvent(t, QEvent(QEvent.Type.Leave))
    assert not t.lit and not tinted()
    d._set_focus_button(t)
    assert t.lit and tinted()  # And on controller/keyboard focus
    assert t.graphicsEffect() is None  # No glow



def test_down_from_series_row_goes_to_storage_and_back_up(detail):
    d = detail
    _, middle, _, _ = _games()
    _start(d, middle)
    assert d.storage_panel.is_active()
    d._set_focus_button(d.next_title_btn)
    d.focus_down()
    assert d._focused_btn is d.storage_panel
    d.storage_panel._select(0)
    d.focus_up()  # Top row: back up to the series row
    assert d._focused_btn is d.prev_title_btn


def test_down_from_main_row_without_series_goes_to_storage(detail):
    d = detail
    _, _, _, alone = _games()
    _start(d, alone)
    d._set_focus_button(d.change_cover_btn)
    d.focus_down()
    assert d._focused_btn is d.storage_panel
    assert not d.focus_prev_button()  # Left from the rows: back to the game list


def test_windows_only_game_greys_out_play_and_setup(detail):
    d = detail
    game = Game(id=9, title="Rust", normalized_title="rust", system="Windows", source="Windows Steam (252490)")
    d.set_game(game)
    d.set_game_playable(False)
    d.reset_button_focus()
    assert not d.setup_btn.isEnabled() and not d.play_btn.isEnabled()
    assert d._focused_btn is d.change_cover_btn
    assert d.storage_panel.is_active()  # Copy / move still possible


def test_emulated_game_has_no_storage(detail):
    d = detail
    game = Game(id=10, title="Zelda", normalized_title="zelda", system="bsnes")
    _start(d, game)
    assert not d.storage_panel.is_active()
    d._set_focus_button(d.change_cover_btn)
    assert not d.focus_down()


def test_main_buttons_equally_wide(detail):
    d = detail
    assert d.play_btn.width() == d.setup_btn.width() == d.change_cover_btn.width()
