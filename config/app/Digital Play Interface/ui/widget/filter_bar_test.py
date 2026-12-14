"""The filter's controller cursor shows a source's tooltip, as the mouse does."""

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


def test_the_cursor_on_a_source_shows_its_name(app):
    bar = FilterBar()
    bar.resize(300, 60)
    bar.show()
    bar.set_choices(sources=["steamdb", "backloggd"])
    app.processEvents()
    bar.set_lit(True)  # On the orders' line: no tooltip
    assert hidden()
    tips = {"steamdb": get_shown_source_name("steamdb"), "backloggd": get_shown_source_name("backloggd")}
    assert bar.move(1, 0)  # Down to the sources
    assert QToolTip.isVisible() and QToolTip.text() == tips[bar._cells[bar._cursor].value]
    assert bar.move(0, 1) or bar.move(0, -1)  # To the other one
    assert QToolTip.text() == tips[bar._cells[bar._cursor].value]
    assert bar.move(-1, 0)  # Back up to the orders
    assert hidden()
    bar.move(1, 0)
    bar.set_lit(False)  # The cursor gone
    assert hidden()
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
    for i, cell in enumerate(bar._cells):
        QTest.mouseMove(bar, cell.rect.center().toPoint())
        app.processEvents()
        assert bar._cursor == i and bar._hovered
    QTest.mouseMove(bar, bar.rect().bottomRight())  # Off every cell
    assert not bar._hovered
    bar.close()


def test_a_platform_has_no_tooltip(app):
    """The consoles' column shows no text on hover."""
    from PyQt6.QtCore import QEvent, QPoint
    from PyQt6.QtGui import QHelpEvent
    from ui.widget.filter_bar import PlatformBar
    bar = PlatformBar()
    bar.resize(90, 200)
    bar.show()
    bar.set_choices(platforms=["Nintendo Switch"])
    app.processEvents()
    QToolTip.showText(bar.mapToGlobal(QPoint(0, 0)), "before", bar)
    cell = bar._cells[0].rect.center().toPoint()
    app.sendEvent(bar, QHelpEvent(QEvent.Type.ToolTip, cell, bar.mapToGlobal(cell)))
    assert hidden()
    bar.close()
