"""The controllers above Play: P1, P2, ... in their colours, each one's last press fading, the others than P1 walking."""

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
    bar.press(1, "X")  # P1: moves through the interface, nothing over its label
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
    image = QImage(96, 64, QImage.Format.Format_ARGB32)
    for button in ("A", "B", "X", "Y", "UP", "DOWN", "LEFT", "RIGHT", "LB", "RB", "LT", "RT", "LS", "RS",
                   "START", "BACK", "GUIDE", "SHARE", "TOUCHPAD"):
        image.fill(0)
        p = QPainter(image)
        controller_bar.paint_glyph(p, QPointF(48, 32), 22, button)
        p.end()
        assert any(image.pixel(x, y) >> 24 for x in range(96) for y in range(64)), button


def test_a_face_button_shows_as_every_kind_of_game_shows_it():
    """Side by side, the same whatever pressed it: Xbox's green A, PlayStation's cross (Nintendo's games go by the
    Xbox letters)."""
    from PyQt6.QtCore import QPointF
    from PyQt6.QtGui import QColor, QImage, QPainter
    image = QImage(96, 64, QImage.Format.Format_ARGB32)
    image.fill(0)
    p = QPainter(image)
    controller_bar.paint_glyph(p, QPointF(48, 32), 22, "A")
    p.end()
    columns = {x for x in range(96) for y in range(64) if image.pixel(x, y) >> 24}
    assert 1.5 * 22 * controller_bar.CELL < max(columns) - min(columns) < 2.5 * 22 * controller_bar.CELL  # Two
    colours = {QColor(image.pixel(x, y)).name() for x in range(96) for y in range(64)}
    assert controller_bar.XBOX_FACE["A"] in colours


def _bar(app, n=3):
    page = QWidget()
    page.resize(800, 600)
    play = QPushButton("Play", page)
    play.setGeometry(100, 300, 180, 28)
    bar = ControllerBar(page)
    bar.follow(play)
    bar.set_players([(i, "xbox", 20 + i) for i in range(1, n + 1)])
    page.show()
    return page, bar


def _later(monkeypatch, stage, ms):
    """The stage's clock ms on, and a tick."""
    now = stage._clock.elapsed()
    monkeypatch.setattr(stage._clock, "elapsed", lambda: now + ms)
    stage._tick()


def test_a_player_but_p1_walks_its_label_and_it_stays_where_left(app, monkeypatch):
    page, bar = _bar(app)
    bar.walk(21, 1.0, 0.0)  # P1: moves through the interface, never walks
    assert not bar.walking(21) and bar._stage is None
    bar.walk(22, 0.0, 0.0)  # Standing: stays in its row
    assert not bar.walking(22)
    bar.walk(22, 1.0, 0.0)  # P2 off to the right
    stage = bar.stage()
    home = stage._home(22)
    assert bar.walking(22) and stage.position(22) == home and stage._timer.isActive()
    _later(monkeypatch, stage, 500)
    at = stage.position(22)
    assert at.x() == pytest.approx(home.x() + 0.5 * 260, abs=1) and at.y() == home.y()
    bar.walk(22, 0.0, 0.0)  # Let go: it stays there, nothing ticks
    _later(monkeypatch, stage, 100)
    assert stage.position(22) == at and not stage._timer.isActive() and bar.walking(22)
    page.close()


def test_the_right_stick_turns_a_label_all_the_way_round_and_it_keeps_that_angle(app, monkeypatch):
    page, bar = _bar(app)
    bar.aim(21, 1.0, 0.0)  # P1: never
    assert not bar.walking(21)
    bar.aim(22, 0.0, 0.0)  # Let go without pushing: stays in its row
    assert not bar.walking(22)
    bar.aim(22, 0.0, 1.0)  # Off its place, pointing down
    stage = bar.stage()
    assert bar.walking(22) and stage.angle(22) == pytest.approx(90)
    bar.aim(22, -1.0, 0.0)  # Pointing left: upside down, not mirrored
    assert stage.angle(22) == pytest.approx(180) and not stage._walkers[22].mirrored
    bar.aim(22, 0.7, -0.7)
    assert stage.angle(22) == pytest.approx(-45)
    bar.aim(22, 0.0, 0.0)  # Let go: kept
    bar.walk(22, -1.0, 0.0)  # Walking doesn't turn it either
    assert stage.angle(22) == pytest.approx(-45) and not stage._walkers[22].mirrored
    page.close()


def test_a_label_kicks_the_one_it_faces_and_touches_p1_too(app, monkeypatch):
    from ui.widget import controller_stage as cs
    page, bar = _bar(app)
    stage = bar.stage()
    bar.kick(23)  # P3 in its row faces right: nobody there
    assert not bar.walking(22) and not bar.walking(21)
    bar.aim(23, -1.0, 0.0)  # Facing left: P2's label beside it, in its row
    _later(monkeypatch, stage, cs.KICK_MS + 50)
    bar.kick(23)
    assert bar.walking(22) and stage._walkers[22].flight is not None and not bar.walking(21)
    bar.kick(21)  # P1 never kicks
    assert stage._walkers.get(21) is None
    _later(monkeypatch, stage, cs.FLIGHT_MS + 400)  # Landed (off the page's left edge, back): it stays there
    walker = stage._walkers[22]
    assert walker.flight is None and stage.position(22) != stage._home(22)
    landed = stage.position(22)
    _later(monkeypatch, stage, 1000)
    assert stage.position(22) == landed
    page.close()


def test_a_kicked_label_bounces_off_the_edges_and_lands_away_from_them(app, monkeypatch):
    from PyQt6.QtCore import QPointF
    from ui.widget import controller_stage as cs
    page, bar = _bar(app)
    stage = bar.stage()
    bar.aim(22, -0.7, -0.7)  # P2 faces up and left, towards the top left corner
    corner = stage._bounds().topLeft()
    stage._walkers[22].at = corner + QPointF(40, 40)
    stage._walkers[21] = cs._Walker(corner + QPointF(12, 12))  # P1 between it and the corner
    bar.kick(22)  # Kicked into the corner
    assert stage._walkers[21].flight is not None
    _later(monkeypatch, stage, cs.FLIGHT_MS + 400)
    landed = stage.position(21)
    inside = stage._bounds().adjusted(cs.EDGE_MARGIN, cs.EDGE_MARGIN, -cs.EDGE_MARGIN, -cs.EDGE_MARGIN)
    assert inside.contains(landed)  # Not stuck in the corner: one can get behind it
    assert landed.x() > inside.left() + 50 and landed.y() > inside.top() + 50  # It bounced back out
    page.close()


def test_a_dash_goes_forward_where_the_label_faces(app, monkeypatch):
    from ui.widget import controller_stage as cs
    page, bar = _bar(app)
    bar.aim(22, 0.0, -1.0)  # Facing up
    stage = bar.stage()
    start = stage.position(22)
    bar.dash(22)
    bar.dash(21)  # P1 never dashes
    assert stage._walkers.get(21) is None
    dash = stage._walkers[22].dashing
    assert len(dash.rings) >= 7 and dash.rings[-1] == pytest.approx(cs.DASH_DISTANCE)  # Rings ahead, to its end
    now = stage._clock.elapsed()
    monkeypatch.setattr(stage._clock, "elapsed", lambda: now + cs.DASH_MS // 3)
    stage._tick()
    assert 0 < len(dash.collected) < len(dash.rings)  # Some collected on the way
    _later(monkeypatch, stage, cs.DASH_MS)
    assert len(dash.collected) == len(dash.rings)
    assert stage._walkers[22].dashing is None  # There: free to move again at once
    assert stage._sparkles  # The last rings' sparkles fading on their own
    moved = stage.position(22) - start
    assert moved.y() == pytest.approx(-cs.DASH_DISTANCE, abs=1) and abs(moved.x()) < 1
    bar.walk(22, 1.0, 0.0)  # Walking right away
    _later(monkeypatch, stage, 100)
    assert stage.position(22).x() > dash.end.x() + 20
    _later(monkeypatch, stage, cs.SPARKLE_MS)
    assert not stage._sparkles
    page.close()


def test_a_walking_label_stays_on_the_page(app, monkeypatch):
    page, bar = _bar(app)
    bar.walk(23, -1.0, -1.0)
    stage = bar.stage()
    _later(monkeypatch, stage, 60_000)  # Long enough to be far off it
    at = stage.position(23)
    assert at.x() == controller_bar.LABEL_WIDTH / 2 and at.y() == controller_bar.LABEL_HEIGHT / 2
    assert stage._walkers[23].mirrored  # Facing left
    page.close()


def test_the_combo_dashes_p1_and_the_new_p1_to_each_others_place(app, monkeypatch):
    page, bar = _bar(app)
    stage = bar.stage()
    bar.walk(23, -0.6, -0.8)  # P3 off on the page
    _later(monkeypatch, stage, 1000)
    bar.walk(23, 0.0, 0.0)
    p3_was, p1_was = stage.position(23), stage._home(21)
    bar.set_players([(1, "xbox", 23), (2, "xbox", 22), (3, "xbox", 21)])  # The combo: P3's controller is P1
    for c in (21, 23):  # Both dashing, rings ahead
        assert stage._walkers[c].run is not None and stage.rings_left(c) >= 3
    _later(monkeypatch, stage, 200)
    assert 0 < stage.rings_left(21) < len(stage._walkers[21].run.rings)  # Some collected on the way
    _later(monkeypatch, stage, 5000)  # There
    _later(monkeypatch, stage, 6000)  # Settled
    assert stage.position(21) == p3_was and not stage._walkers[21].run  # The old P1 where P3 stood
    assert not bar.walking(23) and stage._home(23) == p1_was  # The new P1 in P1's place in the row
    page.close()


def test_a_kicked_p1_swapped_by_the_combo_hands_its_spot_over(app, monkeypatch):
    from PyQt6.QtCore import QPointF
    from ui.widget import controller_stage as cs
    page, bar = _bar(app)
    stage = bar.stage()
    stage._walkers[21] = cs._Walker(QPointF(300, 150))  # P1 kicked out there (the ball)
    p2_was = stage._home(22)
    bar.set_players([(1, "xbox", 22), (2, "xbox", 21), (3, "xbox", 23)])  # P2 does the combo, from its row
    _later(monkeypatch, stage, 5000)
    _later(monkeypatch, stage, 6000)
    assert stage.position(22) == QPointF(300, 150)  # The new P1 (the ball now) where the old one lay
    assert not bar.walking(21) and stage._home(21) == p2_was  # The old P1 in P2's place in the row
    page.close()


def test_a_label_that_becomes_p1_because_p1_unplugged_runs_back(app, monkeypatch):
    page, bar = _bar(app)
    bar.walk(22, -0.6, -0.8)
    stage = bar.stage()
    _later(monkeypatch, stage, 1000)
    bar.walk(22, 0.0, 0.0)
    bar.set_players([(1, "xbox", 22), (2, "xbox", 23)])  # P1 unplugged: P2 moves up
    assert stage.rings_left(22) >= 4
    _later(monkeypatch, stage, 5000)
    _later(monkeypatch, stage, 6000)
    assert not bar.walking(22)
    page.close()

def test_an_unplugged_controllers_label_is_gone_even_walking(app, monkeypatch):
    page, bar = _bar(app)
    bar.walk(23, 0.0, 1.0)
    stage = bar.stage()
    bar.set_players([(1, "xbox", 21), (2, "xbox", 22)])
    assert not bar.walking(23) and stage.isHidden() and not stage._timer.isActive()
    page.close()


def test_a_press_shows_over_a_label_wherever_it_stands(app, monkeypatch):
    from PyQt6.QtGui import QImage, QPainter
    page, bar = _bar(app)
    bar.walk(22, 0.0, -1.0)
    stage = bar.stage()
    _later(monkeypatch, stage, 400)
    bar.press(2, "A")
    assert bar.shown_glyphs() == {2: "A"}
    image = QImage(stage.size(), QImage.Format.Format_ARGB32)
    image.fill(0)
    p = QPainter(image)
    at = stage.position(22)
    bar.paint_glyph_over(p, 22, at)
    p.end()
    y = int(at.y() - controller_bar.GLYPH / 2)
    assert any(image.pixel(x, y) >> 24 for x in range(int(at.x()) - 20, int(at.x()) + 20))  # Over where it stands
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
    page, bar = _bar(app)
    bar.set_battery(21, "low")
    bar.set_battery(23, "wired")
    assert (bar.battery(21), bar.battery(22), bar.battery(23)) == ("low", None, "wired")
    bar.walk(23, 1.0, 0.0)  # Walking: its charge goes with it
    assert bar.battery(23) == "wired"
    bar.set_players([(1, "xbox", 22), (2, "xbox", 23)])  # 21 unplugged: forgotten
    assert bar.battery(21) is None and bar.battery(23) == "wired"
    page.close()


def test_each_player_has_its_colour_and_the_seventeenth_starts_over():
    from ui.theme import PLAYER_COLORS
    from ui.widget.controller_stage import player_color
    assert len(PLAYER_COLORS) == len(set(PLAYER_COLORS)) == 16
    assert player_color(1).name() == "#e8312f" and player_color(2).name() == "#2f7de8"  # Red, blue
    assert player_color(17) == player_color(1)


def test_a_label_draws_its_charge_and_none_unsaid(app):
    from PyQt6.QtCore import QRectF
    from PyQt6.QtGui import QColor, QImage, QPainter
    from ui.widget.controller_stage import paint_label

    def bottom_row(battery):
        image = QImage(28, 18, QImage.Format.Format_ARGB32)
        image.fill(0)
        p = QPainter(image)
        paint_label(p, QRectF(0, 0, 28, 18), 1, battery=battery)
        p.end()
        return [QColor(image.pixel(x, 15)).name() for x in range(5, 23)]
    assert "#6cc04a" in bottom_row("full")
    assert "#6cc04a" not in bottom_row("unknown") and "#e0533d" not in bottom_row(None)
    low = bottom_row("low")
    assert low.count("#e0533d") < bottom_row("full").count("#6cc04a")  # Less of the edge


def test_p1s_label_has_no_legs_off_its_row(app):
    from PyQt6.QtCore import QPointF
    from PyQt6.QtGui import QColor, QImage, QPainter
    from ui.widget.controller_stage import SHOE_COLOR, paint_figure

    def shoes(player):
        image = QImage(60, 60, QImage.Format.Format_ARGB32)
        image.fill(0)
        p = QPainter(image)
        paint_figure(p, QPointF(30, 20), player, 0.0)
        p.end()
        return sum(QColor(image.pixel(x, y)).name() == SHOE_COLOR.name() for x in range(60) for y in range(60))
    assert shoes(2) > 0 and shoes(1) == 0
