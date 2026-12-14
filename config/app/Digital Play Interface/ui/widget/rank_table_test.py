"""The rank table: a source's name too long for its column scrolls while its row is hovered."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QPoint
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from library.registry import Game, Ranking
from ui.widget.rank_table import MARQUEE_START_PAUSE_MS, SOURCE_COLUMN, RankingsTable


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_a_long_name_scrolls_while_hovered(app):
    table = RankingsTable()
    game = Game(id=1, title="A", normalized_title="a", system="Windows",
                rankings=[Ranking("steam250_custom_top", 3), Ranking("hltb_avg_rating", 9)])
    table.set_game(game)
    table.resize(table.base_width(), 200)
    table.show()
    app.processEvents()
    long_row = next(r for r in range(table.rowCount())
                    if table.item(r, SOURCE_COLUMN).text().endswith("(Steam250)"))
    middle = table.visualRect(table.model().index(long_row, SOURCE_COLUMN)).center()
    QTest.mouseMove(table.viewport(), middle)
    app.processEvents()
    assert table._marquee_row == long_row
    QTest.qWait(MARQUEE_START_PAUSE_MS + 200)
    assert table._marquee_offset > 0
    table.grab()  # (Paints the moving name)
    QTest.mouseMove(table.viewport(), QPoint(middle.x(), table.viewport().height() + 50))
    table._hover_row(-1)
    assert not table._marquee_timer.isActive()
    table.close()


@pytest.mark.parametrize("name,shown", [
    ("f(μ rating,# ratings) (Steam250)", "f(μ Rating, # Ratings) (Steam250)"),
    ("# sales (titles) (Wikipedia)", "# Sales (Titles) (Wikipedia)"),
    ("popular (free-to-play) (Steam)", "Popular (Free-To-Play) (Steam)"),
    ("μ rating (HLTB)", "μ Rating (HLTB)"),
])
def test_the_table_capitalizes_the_names_and_spaces_their_commas(name, shown):
    from ui.widget.rank_table import table_name
    assert table_name(name) == shown
