"""Games that stay smaller than the screen: remembered, then played inside gamescope, scaled."""

import shlex

from play import scaled


def test_a_game_remembered_is_played_inside_gamescope_at_its_size(tmp_path, monkeypatch):
    monkeypatch.setattr(scaled.paths, "SCALED_GAMES", tmp_path / "scaled.json")
    monkeypatch.setattr(scaled.shutil, "which", lambda name: "/usr/bin/" + name)
    assert scaled.command_for("pico park", "./game.exe", (3840, 2160)) == "./game.exe"  # Not one (yet)
    scaled.remember("pico park", 1280, 720)
    assert scaled.size("pico park") == (1280, 720)
    command = scaled.command_for("pico park", "./game.exe", (3840, 2160))
    assert command.startswith("gamescope --backend sdl -f -W 3840 -H 2160 -w 1280 -h 720 -S integer -F nearest")
    assert command.endswith(f"-- /bin/sh -c {shlex.quote('./game.exe')}")
    assert scaled.command_for("pico park", "x", None) == "x"  # Screen unknown: as it is


def test_whole_pixels_only_when_the_screen_is_a_whole_multiple_else_plainly_stretched():
    assert "-S integer -F nearest" in scaled.wrap("x", (640, 480), (1280, 960))
    assert "-S fit -F linear" in scaled.wrap("x", (1280, 720), (2560, 1600))  # 2x wide, 2.22x high
    assert "fsr" not in scaled.wrap("x", (1280, 720), (2560, 1600)).lower()  # No upscaler of gamescope's


def test_a_game_as_large_as_the_screen_is_left_alone_and_no_gamescope_starts_it_as_it_is(tmp_path, monkeypatch):
    monkeypatch.setattr(scaled.paths, "SCALED_GAMES", tmp_path / "scaled.json")
    scaled.remember("big", 3840, 2160)
    monkeypatch.setattr(scaled.shutil, "which", lambda name: "/usr/bin/" + name)
    assert scaled.command_for("big", "x", (3840, 2160)) == "x"
    scaled.remember("small", 800, 600)
    monkeypatch.setattr(scaled.shutil, "which", lambda name: None)
    assert scaled.command_for("small", "x", (3840, 2160)) == "x"
