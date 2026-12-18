"""CRT games: the list, where gamescope draws them, their command."""

import csv
import shlex

import paths
from play import crt


def _rows(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def test_every_crt_game_is_a_game_of_the_list():
    games = {(r["Game"], r["Date"]) for r in _rows(paths.GAMES_FILE)}
    rows = _rows(paths.CRT_FILE)
    assert rows
    for row in rows:
        assert (row["Game"], row["Date"]) in games, row
        assert int(row["Width"]) > 0 and int(row["Height"]) > 0 and int(row["Scale"]) >= 1, row
    assert len({(r["Game"], r["Date"]) for r in rows}) == len(rows)


def test_the_picture_is_the_largest_whole_multiple_centred():
    assert crt.picture((320, 200), (3840, 2160)) == (320, 80, 3200, 2000)
    assert crt.picture((640, 480), (1920, 1080)) == (320, 60, 1280, 960)
    assert crt.picture((1024, 768), (1280, 800)) == (128, 16, 1024, 768)


def test_the_game_runs_in_gamescope_with_the_preset_on_its_pixels():
    command = crt.wrap("cd '/g'; game.exe", (320, 200), (3840, 2160))
    words = shlex.split(command)
    env = dict(w.split("=", 1) for w in words[:words.index("gamescope")])
    assert env["ENABLE_VKSLANG"] == "1" and env["VKSLANG_PROCESS"] == "gamescope"
    assert env["VKSLANG_PRESET"] == str(paths.CRT_PRESET)
    assert env["VKSLANG_SOURCE_RES"] == "320x200"
    assert env["VKSLANG_SOURCE_RECT"] == "320,80,3200x2000"
    assert env["VKSLANG_DISPLAY_RECT"] == "4:3"
    rest = words[words.index("gamescope"):]
    assert rest[rest.index("-w") + 1] == "320" and rest[rest.index("-h") + 1] == "200"
    assert rest[rest.index("-W") + 1] == "3840" and rest[rest.index("-H") + 1] == "2160"
    assert rest[-4:] == ["--", "/bin/sh", "-c", "cd '/g'; game.exe"]


def test_only_crt_games_are_wrapped_and_only_where_it_can(monkeypatch):
    monkeypatch.setattr(crt, "resolution", lambda title: (640, 480, 1) if title == "fallout" else None)
    monkeypatch.setattr(crt, "available", lambda: True)
    assert crt.command_for("other", "x", (1920, 1080)) == "x"
    assert crt.command_for("fallout", "x", None) == "x"
    assert crt.command_for("fallout", "x", (1920, 1080)).startswith("ENABLE_VKSLANG=1 ")
    monkeypatch.setattr(crt, "available", lambda: False)
    assert crt.command_for("fallout", "x", (1920, 1080)) == "x"


def test_a_scaled_game_gets_a_larger_gamescope_screen_and_the_preset_its_own_pixels():
    words = shlex.split(crt.wrap("game", (320, 224), (3840, 2160), scale=4))
    rest = words[words.index("gamescope"):]
    assert rest[rest.index("-w") + 1] == "1280" and rest[rest.index("-h") + 1] == "896"
    env = dict(w.split("=", 1) for w in words[:words.index("gamescope")])
    assert env["VKSLANG_SOURCE_RES"] == "320x224"
    assert env["VKSLANG_SOURCE_RECT"] == "640,184,2560x1792"
