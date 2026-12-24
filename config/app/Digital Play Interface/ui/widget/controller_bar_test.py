"""The controllers above Play: P1, P2, ... and each one's last press, fading."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QPushButton, QWidget

from ui.widget import controller_bar
from ui.widget.controller_bar import ControllerBar, glyph_opacity, glyph_scale


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_a_glyph_pops_then_fades_over_three_seconds():
    assert glyph_scale(0) == controller_bar.POP_SCALE and glyph_scale(controller_bar.POP_MS) == 1
    assert glyph_opacity(0) == 1 and glyph_opacity(1500) == pytest.approx(0.5) and glyph_opacity(3000) == 0


def test_one_label_per_controller_from_plays_left_edge_rightwards(app):
    page = QWidget()
    page.resize(800, 600)
    play = QPushButton("Play", page)
    play.setGeometry(100, 300, 180, 28)
    bar = ControllerBar(page)
    bar.follow(play)
    page.show()
    assert bar.isHidden()  # No controller
    bar.set_players([(2, "playstation"), (1, "xbox")])
    assert bar.players() == [1, 2] and bar.isVisible()
    two = bar.width()
    bar.set_players([(1, "xbox"), (2, "playstation"), (3, "xbox")])
    assert bar.width() == two + controller_bar.LABEL_WIDTH + controller_bar.SPACING  # It grows to the right
    assert bar.x() + controller_bar.MARGIN == play.x()  # P1 above Play's left edge
    assert bar.geometry().bottom() < play.y()  # On top of it
    play.move(120, 340)
    assert bar.x() + controller_bar.MARGIN == 120 and bar.geometry().bottom() < 340  # Following it
    page.close()


def test_a_press_shows_over_its_player_until_it_fades(app, monkeypatch):
    page = QWidget()
    bar = ControllerBar(page)
    bar.set_players([(1, "xbox"), (2, "playstation")])
    bar.press(2, "A")
    bar.press(5, "B")  # No such player
    assert bar.shown_glyphs() == {2: "A"}
    bar.press(2, "LT")  # The last press replaces the one before
    assert bar.shown_glyphs() == {2: "LT"}
    monkeypatch.setattr(bar._clock, "elapsed", lambda: 10**9)  # Long after
    assert bar.shown_glyphs() == {}
    bar._tick()
    assert not bar._timer.isActive()


def test_every_glyph_paints(app):
    from PyQt6.QtCore import QPointF
    from PyQt6.QtGui import QImage, QPainter
    image = QImage(64, 64, QImage.Format.Format_ARGB32)
    for kind in ("xbox", "playstation", "nintendo"):
        for button in ("A", "B", "X", "Y", "UP", "DOWN", "LEFT", "RIGHT", "LB", "RB", "LT", "RT", "LS", "RS",
                       "START", "BACK", "GUIDE", "SHARE", "TOUCHPAD"):
            image.fill(0)
            p = QPainter(image)
            controller_bar.paint_glyph(p, QPointF(32, 32), 22, button, kind)
            p.end()
            assert any(image.pixel(x, y) >> 24 for x in range(64) for y in range(64)), (kind, button)
