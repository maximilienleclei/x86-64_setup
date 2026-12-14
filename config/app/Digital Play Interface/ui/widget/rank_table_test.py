"""The rank table: each source's name whole, on one line, in the biggest font that fits."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtGui import QFont, QFontMetrics
from PyQt6.QtWidgets import QApplication

from library.registry import Game, Ranking
from ui.widget.info_table import FONT_PX
from ui.widget.rank_table import RankingsTable, fitting_font


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_a_name_too_long_for_its_column_gets_the_biggest_font_that_fits(app):
    font = QFont()
    font.setPixelSize(FONT_PX)
    short, long = "μ Rating | HLTB", "f(μ Rating, # Ratings) | Steam250"
    width = QFontMetrics(font).horizontalAdvance(long) - 20
    assert fitting_font(font, short, width).pixelSize() == FONT_PX  # Fits: as it is
    fitted = fitting_font(font, long, width)
    assert fitted.pixelSize() < FONT_PX
    assert QFontMetrics(fitted).horizontalAdvance(long) <= width
    bigger = QFont(fitted)
    bigger.setPixelSize(fitted.pixelSize() + 1)
    assert QFontMetrics(bigger).horizontalAdvance(long) > width  # The biggest that fits


def test_the_names_are_on_one_line(app):
    table = RankingsTable()
    game = Game(id=1, title="A", normalized_title="a", system="Windows",
                rankings=[Ranking("steam250_custom_top", 3), Ranking("hltb_avg_rating", 9)])
    table.set_game(game)
    table.resize(table.base_width(), 200)  # Tall rows: room for a second line, not taken
    table.show()
    app.processEvents()
    assert not table.wordWrap()
    table.grab()  # (Paints through the delegate)
    table.close()


@pytest.mark.parametrize("name,shown", [
    ("f(μ rating,# ratings) | Steam250", "f(μ Rating, # Ratings) | Steam250"),
    ("# sales (titles) | Wikipedia", "# Sales (Titles) | Wikipedia"),
    ("popular free-to-play | Steam", "Popular Free-To-Play | Steam"),
    ("μ rating | HLTB", "μ Rating | HLTB"),
])
def test_the_table_capitalizes_the_names_and_spaces_their_commas(name, shown):
    from ui.theme import shown_name
    assert shown_name(name) == shown


def test_each_source_has_its_own_row_blank_where_the_game_has_none(app):
    from ui.theme import SOURCES, get_shown_source_name
    table = RankingsTable()
    table.set_game(Game(id=1, title="A", normalized_title="a", system="Windows",
                        rankings=[Ranking("steam250_custom_top", 3), Ranking("backloggd_avg_rating", 9)]))
    assert table.rowCount() == len(SOURCES)
    keys = list(SOURCES)
    for row, source in enumerate(keys):
        item = table.item(row, 2)
        if source in ("steam250_custom_top", "backloggd_avg_rating"):
            assert item.text() == get_shown_source_name(source)
        else:
            assert item is None and table.item(row, 0) is None and table.item(row, 1) is None
    table.set_game(Game(id=2, title="B", normalized_title="b", system="Windows"))
    assert table.rowCount() == len(SOURCES) and all(table.item(r, 2) is None for r in range(len(SOURCES)))


def test_the_change_and_rank_columns_are_narrow_the_names_take_the_rest(app):
    from ui.widget.rank_table import CHANGE_WIDTH, RANK_WIDTH
    table = RankingsTable()
    assert [table.columnWidth(c) for c in range(2)] == [CHANGE_WIDTH, RANK_WIDTH]
    assert sum(table.columnWidth(c) for c in range(3)) == table.base_width()
