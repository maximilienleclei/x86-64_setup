"""The filter's cursor (the controller's or the mouse's) on a source shows its name, right of its dot."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QToolTip

from ui.theme import get_shown_source_name
from ui.widget.filter_bar import FilterBar


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def hidden() -> bool:
    """Qt hides a tooltip a moment after it's told to."""
    for _ in range(50):
        if not QToolTip.isVisible():
            break
        QTest.qWait(20)
    return not QToolTip.isVisible()


def tip(bar) -> str | None:
    """The source's name shown, None: none."""
    return bar._tip.text() if bar._tip is not None and bar._tip.isVisible() else None


def test_the_cursor_on_a_source_shows_its_name_right_of_its_dot(app):
    from ui.widget.filter_bar import SOURCE_DOT, TIP_GAP
    bar = FilterBar()
    bar.resize(300, 60)
    bar.show()
    bar.set_choices(sources=["steamdb", "backloggd"])
    app.processEvents()
    bar.set_lit(True)  # On the orders' line: no name
    assert tip(bar) is None
    names = {"steamdb": get_shown_source_name("steamdb"), "backloggd": get_shown_source_name("backloggd")}
    assert bar.move(1, 0)  # Down to the sources
    cell = bar._cells[bar._cursor]
    assert tip(bar) == names[cell.value]
    dot_right = bar.mapTo(bar.window(), cell.rect.center().toPoint()).x() + SOURCE_DOT / 2
    assert abs(bar._tip.x() - (dot_right + TIP_GAP)) <= 1  # Just right of its dot
    middle = bar.mapTo(bar.window(), cell.rect.center().toPoint()).y()
    assert abs(bar._tip.geometry().center().y() - middle) <= 1  # Level with it
    assert bar.move(0, 1) or bar.move(0, -1)  # To the other one
    assert tip(bar) == names[bar._cells[bar._cursor].value]
    assert bar.move(-1, 0)  # Back up to the orders
    assert tip(bar) is None
    bar.move(1, 0)
    bar.set_lit(False)  # The cursor gone
    assert tip(bar) is None
    bar.close()


def test_the_mouse_over_a_source_shows_its_name(app):
    from ui.input.input_mode import mode
    bar = FilterBar()
    bar.resize(300, 60)
    bar.show()
    bar.set_choices(sources=["steamdb", "backloggd"])
    app.processEvents()
    mode.use_mouse()
    dot = next(c for c in bar._cells if c.kind == "source")
    QTest.mouseMove(bar, dot.rect.center().toPoint())
    assert tip(bar) == get_shown_source_name(dot.value)
    order = next(c for c in bar._cells if c.kind == "order")
    QTest.mouseMove(bar, order.rect.center().toPoint())
    assert tip(bar) is None
    bar.close()


def test_a_click_moves_the_cursor_there(app):
    """One outline: the controller's cursor follows the mouse."""
    from PyQt6.QtCore import Qt
    bar = FilterBar()
    bar.resize(300, 60)
    bar.show()
    bar.set_choices(sources=["steamdb", "backloggd"])
    app.processEvents()
    bar.set_lit(True)
    bar.move(1, 0)
    other = next(i for i, c in enumerate(bar._cells) if c.kind == "source" and i != bar._cursor)
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar._cells[other].rect.center().toPoint())
    assert bar._cursor == other and bar.source == bar._cells[other].value
    bar.close()


def test_the_mouse_over_a_cell_outlines_it_as_the_cursor(app):
    bar = FilterBar()
    bar.resize(300, 60)
    bar.show()
    bar.set_choices(sources=["steamdb", "backloggd"])
    app.processEvents()
    QTest.mouseMove(bar, bar.rect().bottomRight())  # (Qt sends no move to where the pointer already is)
    for i, cell in enumerate(bar._cells):
        QTest.mouseMove(bar, cell.rect.center().toPoint())
        app.processEvents()
        assert bar._cursor == i and bar._hovered
    QTest.mouseMove(bar, bar.rect().bottomRight())  # Off every cell
    assert not bar._hovered
    bar.close()


def test_a_platform_has_no_tooltip(app):
    """The consoles' column shows no text on hover."""
    from PyQt6.QtCore import QEvent
    from PyQt6.QtGui import QHelpEvent
    from ui.widget.filter_bar import PlatformBar
    bar = PlatformBar()
    bar.resize(90, 200)
    bar.show()
    bar.set_choices(platforms=["Nintendo Switch"])
    app.processEvents()
    from ui.input.input_mode import mode
    mode.use_mouse()
    cell = bar._cells[0].rect.center().toPoint()
    QTest.mouseMove(bar, cell)
    app.sendEvent(bar, QHelpEvent(QEvent.Type.ToolTip, cell, bar.mapToGlobal(cell)))
    assert hidden() and tip(bar) is None
    bar.close()


def test_the_dots_under_a_source_s_name_are_hidden(app):
    from ui.widget.filter_bar import SourceBar
    bar = SourceBar()
    bar.resize(300, 24)
    bar.show()
    bar.set_choices(sources=["steamdb", "backloggd", "hltb_completions", "steam250_ratings", "gamalytic_sales"])
    app.processEvents()
    bar.set_lit(True)
    named = bar.tip_cell()
    covered = [c for c in bar._cells if bar._covered(c)]
    assert named is not None and covered and named not in covered
    assert all(c.rect.left() > named.rect.left() for c in covered)
    bar.set_lit(False)
    assert not any(bar._covered(c) for c in bar._cells)
    bar.close()


def test_past_the_middle_a_source_s_name_goes_left_of_its_dot(app):
    """16 sources: from the 10th on (after μ rating | SteamDB), the name left of the dot."""
    from ui.theme import SOURCES
    from ui.widget.filter_bar import SourceBar
    bar = SourceBar()
    bar.resize(400, 24)
    bar.show()
    bar.set_choices(sources=list(SOURCES))
    app.processEvents()
    bar.set_lit(True)
    sources = [c for c in bar._cells if c.kind == "source"]
    sides = {}
    for i, cell in enumerate(sources):
        bar._cursor = bar._cells.index(cell)
        bar._update_tip()
        dot = bar.mapTo(bar.window(), cell.rect.center().toPoint()).x()
        sides[cell.value] = "left" if bar._tip.geometry().right() < dot else "right"
        covered = [c for c in sources if bar._covered(c)]
        assert covered and all((c.rect.left() < cell.rect.left()) == (sides[cell.value] == "left") for c in covered)
    keys = list(SOURCES)
    after = keys.index("steamdb_avg_rating") + 1
    assert all(sides[k] == "right" for k in keys[:after]) and all(sides[k] == "left" for k in keys[after:])
    bar.close()


def test_the_shown_game_s_platform_is_marked(app):
    """A bar on each of the four edges of the detail page's game's platform, none on the others."""
    from PyQt6.QtGui import QColor
    from ui.theme import TEXT
    from ui.widget.filter_bar import CURRENT_BAR_INSET, CURRENT_BAR_WIDTH, PlatformBar
    bar = PlatformBar()
    bar.resize(90, 120)
    bar.set_choices(platforms=["Nintendo Switch", "PlayStation 2", "Xbox"])
    bar.set_current({"PlayStation 2"})
    image = bar.grab().toImage()
    for x in (CURRENT_BAR_INSET + CURRENT_BAR_WIDTH / 2, bar.width() - CURRENT_BAR_INSET - CURRENT_BAR_WIDTH / 2):
        marked = {c.value: image.pixelColor(int(x), int(c.rect.center().y())) == QColor(TEXT) for c in bar._cells}
        assert marked == {"Nintendo Switch": False, "PlayStation 2": True, "Xbox": False}
    for edge in (lambda r: round(r.top()), lambda r: round(r.bottom()) - 1):
        marked = {c.value: image.pixelColor(bar.width() // 2, edge(c.rect)) == QColor(TEXT) for c in bar._cells}
        assert marked == {"Nintendo Switch": False, "PlayStation 2": True, "Xbox": False}
    bar.set_current(set())
    image = bar.grab().toImage()
    x = bar.width() - CURRENT_BAR_INSET - CURRENT_BAR_WIDTH / 2
    assert not any(image.pixelColor(int(x), int(c.rect.center().y())) == QColor(TEXT) for c in bar._cells)


def test_entering_the_sorting_row_lands_on_the_chosen_order(app):
    """Not on its first cell: on the order sorting the list (from above, from below); from the side (Right from
    the platforms' column): its first cell, the one next to it."""
    from ui.widget.filter_bar import FilterBar
    bar = FilterBar()
    bar.resize(400, 24)
    bar.set_choices()
    values = [c.value for c in bar._cells]
    chosen = values[2]
    bar.choose("order", chosen)
    for from_below in (False, True):
        bar.set_lit(False)
        bar.set_lit(True, from_below)
        assert bar._cells[bar._cursor].value == chosen
    bar.cursor_to_height(5)
    assert bar._cursor == 0
