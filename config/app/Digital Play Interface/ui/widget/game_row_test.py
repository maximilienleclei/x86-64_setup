"""The game list's rows: no hover highlight while keys were used last (the pointer hidden)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtWidgets import QApplication, QListWidget, QListWidgetItem, QStyle, QStyleOptionViewItem


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _hover_painted(app) -> bool:
    from ui.widget.game_row import GameItemDelegate
    view = QListWidget()
    delegate = GameItemDelegate(view)
    view.addItem(QListWidgetItem("x"))
    option = QStyleOptionViewItem()
    option.rect = QRect(0, 0, 200, 30)
    option.state = QStyle.StateFlag.State_MouseOver | QStyle.StateFlag.State_Enabled
    image = QImage(200, 30, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    with QPainter(image) as p:
        delegate.paint(p, option, view.model().index(0, 0))
    return image.pixelColor(100, 15).alpha() > 0


def test_no_hover_highlight_while_keys_are_used(app):
    from ui.input.input_mode import mode
    mode.use_keys()
    assert not _hover_painted(app)  # Where Qt still thinks the hidden pointer is: nothing
    mode.use_mouse()
    assert _hover_painted(app)
