"""The filter's cells: the cursor (the controller's or the mouse's), the platforms' column."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QToolTip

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


def test_a_click_moves_the_cursor_there(app):
    """One outline: the controller's cursor follows the mouse."""
    from PyQt6.QtCore import Qt
    bar = FilterBar()
    bar.resize(300, 60)
    bar.show()
    bar.set_choices()
    app.processEvents()
    bar.set_lit(True)
    other = next(i for i in range(len(bar._cells)) if i != bar._cursor)
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar._cells[other].rect.center().toPoint())
    assert bar._cursor == other and bar.order == bar._cells[other].value
    bar.close()


def test_the_mouse_over_a_cell_outlines_it_as_the_cursor(app):
    bar = FilterBar()
    bar.resize(400, 60)  # Room beyond the last cell
    bar.show()
    bar.set_choices()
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
    assert hidden()
    bar.close()


def test_the_shown_game_s_platform_is_marked(app):
    """The four corners of the detail page's game's platform, none on the others; nothing between them."""
    from PyQt6.QtGui import QColor
    from ui.theme import TEXT
    from ui.widget.filter_bar import PlatformBar
    bar = PlatformBar()
    bar.resize(90, 120)
    bar.set_choices(platforms=["Nintendo Switch", "PlayStation 2", "Xbox"])

    def marked(image, x, edge):
        return {c.value for c in bar._cells if image.pixelColor(x, edge(c.rect)) == QColor(TEXT)}

    edges = (lambda r: round(r.top()), lambda r: round(r.bottom()) - 1)
    bar.set_current({"PlayStation 2"})
    image = bar.grab().toImage()
    for edge in edges:
        for x in (0, 3, bar.width() - 4, bar.width() - 1):
            assert marked(image, x, edge) == {"PlayStation 2"}
        assert not marked(image, bar.width() // 2, edge)
    for x in (0, bar.width() - 1):
        assert not marked(image, x, lambda r: round(r.center().y()))
    bar.set_current(set())
    image = bar.grab().toImage()
    assert not any(marked(image, x, edge) for x in (0, bar.width() - 1) for edge in edges)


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
