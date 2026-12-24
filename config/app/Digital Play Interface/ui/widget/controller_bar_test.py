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
    bar.set_players([(2, "playstation", 21), (1, "xbox", 20)])
    assert bar.players() == [1, 2] and bar.isVisible()
    two = bar.width()
    bar.set_players([(1, "xbox", 20), (2, "playstation", 21), (3, "xbox", 22)])
    assert bar.width() == two + controller_bar.LABEL_WIDTH + controller_bar.SPACING  # It grows to the right
    assert bar.x() + controller_bar.MARGIN == play.x()  # P1 above Play's left edge
    assert bar.geometry().bottom() < play.y()  # On top of it
    play.move(120, 340)
    assert bar.x() + controller_bar.MARGIN == 120 and bar.geometry().bottom() < 340  # Following it
    page.close()


def test_a_press_shows_over_its_player_until_it_fades(app, monkeypatch):
    page = QWidget()
    bar = ControllerBar(page)
    bar.set_players([(1, "xbox", 20), (2, "playstation", 21)])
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


def _bar(app, n=3):
    page = QWidget()
    page.resize(800, 600)
    play = QPushButton("Play", page)
    play.setGeometry(100, 300, 180, 28)
    bar = ControllerBar(page)
    bar.follow(play)
    bar.set_players([(i, "xbox", 20 + i) for i in range(1, n + 1)])
    page.show()
    orders = []
    bar.order_changed.connect(orders.append)
    return page, bar, orders


def test_a_label_picked_up_swaps_along_the_row_until_put_down(app):
    page, bar, orders = _bar(app)
    bar.enter()
    assert bar.step(1) and bar.picked() is None  # The focus on P2
    bar.activate()  # P2's controller picked up: it stands on its legs
    assert bar.picked() == 22 and bar._stage.mode == "held"
    assert bar.step(1) and bar.order() == [21, 23, 22]  # Swapped with P3
    assert not bar.step(1)  # The row's end
    assert bar.step(-1) and bar.step(-1) and bar.order() == [22, 21, 23]  # On to P1's place
    assert orders == []  # Nothing renumbered while it moves
    bar.activate()  # Put down: the players are numbered so
    assert bar.picked() is None and bar._stage.mode is None
    assert orders == [[22, 21, 23]] and bar.label_of(22) == ("P1", True)
    bar.set_players([(1, "xbox", 22), (2, "xbox", 21), (3, "xbox", 23)])  # The reader's answer: nothing changes
    assert bar.order() == [22, 21, 23]
    page.close()


def test_a_controller_plugged_while_one_is_picked_up_puts_it_back(app):
    page, bar, orders = _bar(app)
    bar.enter()
    bar.activate()
    bar.step(1)
    bar.set_players([(1, "xbox", 21), (2, "xbox", 22), (3, "xbox", 23), (4, "xbox", 24)])
    assert bar.picked() is None and bar.order() == [21, 22, 23, 24] and orders == []
    page.close()


def test_a_press_shows_over_its_controller_wherever_it_stands(app):
    page, bar, _ = _bar(app)
    bar.enter()
    bar.activate()
    bar.step(1)  # P1's controller now in P2's place (not put down: still the reader's P1)
    bar.press(1, "A")
    assert bar.shown_glyphs() == {2: "A"}
    page.close()


def test_a_label_dragged_onto_the_row_takes_that_place(app):
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    page, bar, orders = _bar(app)
    start = bar.slot_center(21).toPoint()
    QTest.mousePress(bar, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(bar, start + QPoint(10, -30))
    assert bar._stage.mode == "drag"
    QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, pos=bar.slot_center(23).toPoint())
    assert bar.order() == [22, 23, 21] and orders == [[22, 23, 21]] and bar._stage.mode is None
    page.close()


def test_a_label_let_go_away_from_the_row_runs_back_collecting_rings(app, monkeypatch):
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    page, bar, orders = _bar(app)
    start = bar.slot_center(22).toPoint()
    QTest.mousePress(bar, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(bar, start + QPoint(-5, -120))
    QTest.mouseMove(bar, start + QPoint(-90, -200))
    QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, pos=start + QPoint(-90, -200))
    stage = bar._stage
    assert stage.mode == "run" and stage.rings_left() >= 4 and orders == []
    now = stage._clock.elapsed()
    monkeypatch.setattr(stage._clock, "elapsed", lambda: now + 200)  # Partway: some rings collected
    stage._tick()
    assert 0 < stage.rings_left() < len(stage._run.rings)
    home = []
    stage.on_home = home.append
    monkeypatch.setattr(stage._clock, "elapsed", lambda: now + 5000)
    stage._tick()  # There
    monkeypatch.setattr(stage._clock, "elapsed", lambda: now + 6000)
    stage._tick()  # Upright: back in its row
    assert home == [22] and stage.mode is None and bar.order() == [21, 22, 23]
    page.close()


def test_a_runner_leans_along_its_way_legs_under_it():
    from PyQt6.QtCore import QPointF
    from ui.widget.controller_stage import pose, ring_distances
    at, angle, mirrored = pose(QPointF(0, 0), QPointF(100, 0), 50)
    assert (at, angle, mirrored) == (QPointF(50, 0), 0, False)
    _, angle, mirrored = pose(QPointF(100, 100), QPointF(0, 0), 10)  # Up and to the left
    assert mirrored and angle == pytest.approx(-45)  # Mirrored, not upside down
    at, _, _ = pose(QPointF(0, 0), QPointF(30, 40), 999)
    assert at == QPointF(30, 40)  # Never beyond its place
    rings = ring_distances(200)
    assert rings and min(rings) >= 22 and rings[-1] == 200  # The last one on its place
    assert all(b - a == pytest.approx(34) for a, b in zip(rings, rings[1:]))
    assert ring_distances(30) == [30]  # A short way: just the one on its place


def test_each_controllers_charge_shows_on_its_label_wherever_it_stands(app):
    page, bar, _ = _bar(app)
    bar.set_battery(21, "low")
    bar.set_battery(23, "wired")
    assert (bar.battery(21), bar.battery(22), bar.battery(23)) == ("low", None, "wired")
    bar.enter()
    bar.activate()
    bar.step(1)  # P1's controller moved: its charge goes with it
    assert bar.battery(21) == "low"
    bar.set_players([(1, "xbox", 22), (2, "xbox", 23)])  # 21 unplugged: forgotten
    assert bar.battery(21) is None and bar.battery(23) == "wired"
    page.close()


def test_a_label_draws_its_charge_and_none_unsaid(app):
    from PyQt6.QtCore import QRectF
    from PyQt6.QtGui import QColor, QImage, QPainter
    from ui.widget.controller_stage import paint_label

    def bottom_row(battery):
        image = QImage(28, 18, QImage.Format.Format_ARGB32)
        image.fill(0)
        p = QPainter(image)
        paint_label(p, QRectF(0, 0, 28, 18), "P1", True, battery=battery)
        p.end()
        return [QColor(image.pixel(x, 15)).name() for x in range(5, 23)]
    assert "#6cc04a" in bottom_row("full")
    assert "#6cc04a" not in bottom_row("unknown") and "#e0533d" not in bottom_row(None)
    low = bottom_row("low")
    assert low.count("#e0533d") < bottom_row("full").count("#6cc04a")  # Less of the edge
