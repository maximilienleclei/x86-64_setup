"""A Windows game's Steam app ID when the library has none: its folder's, else Ludusavi's by name."""

from play import steam_id
from play.exe_guess import build_index

INDEX = build_index({"OneShot": {"steam": {"id": 420530}}, "Mafia": {"launch": {"<base>/game.exe": [{}]}}})


def test_the_folders_appmanifest_first_then_a_steam_appid_txt(tmp_path):
    game = tmp_path / "Game"
    (game / "steamapps").mkdir(parents=True)
    (game / "bin").mkdir()
    (game / "bin/steam_appid.txt").write_text("480\n")
    assert steam_id.in_folder(game) == 480
    (game / "steamapps/appmanifest_1509960.acf").write_text("x")
    assert steam_id.in_folder(game) == 1509960
    assert steam_id.of([], [str(game)], INDEX) == (1509960, None)


def test_else_by_name_from_ludusavis_manifest_if_steams_launch_entries_confirm_it(tmp_path, monkeypatch):
    from play import steam_launch
    monkeypatch.setattr(steam_launch.paths, "STEAM_LAUNCHES", tmp_path / "steam_launch.json")
    assert INDEX["ids"] == {"oneshot": 420530}  # (Every game on Steam, whether it lists a launch file or not)
    game = tmp_path / "OneShot"
    game.mkdir()
    (game / "oneshot.exe").write_bytes(b"x")
    assert steam_id.of(["One Shot", "OneShot"], [str(game)], INDEX) == (None, 420530)  # Not known yet: to ask
    (tmp_path / "steam_launch.json").write_text('{"420530": [{"executable": "steamshim.exe"}]}')
    assert steam_id.of(["OneShot"], [str(game)], INDEX) == (None, None)  # Another game of that name
    (game / "steamshim.exe").write_bytes(b"x")
    assert steam_id.of(["OneShot"], [str(game)], INDEX) == (420530, None)  # Its program there: it
    assert steam_id.of(["Mafia"], [str(game)], INDEX) == (None, None)


def test_a_game_steam_sells_under_another_name_the_edition_its_folder_has(tmp_path, monkeypatch):
    from play import steam_launch
    monkeypatch.setattr(steam_launch.paths, "STEAM_LAUNCHES", tmp_path / "steam_launch.json")
    (tmp_path / "steam_launch.json").write_text(
        '{"211420": [{"executable": "DATA/DARKSOULS.exe"}], "570940": [{"executable": "DarkSoulsRemastered.exe"}]}')
    assert steam_id.candidates(["Dark Souls"], INDEX) == [211420, 570940]  # (library/steam_names.tsv)
    game = tmp_path / "Dark Souls"
    game.mkdir()
    (game / "DarkSoulsRemastered.exe").write_bytes(b"x")
    assert steam_id.of(["Dark Souls"], [str(game)], INDEX) == (570940, None)


def test_every_game_steam_sells_under_another_name_is_one_of_the_library():
    import csv
    import paths
    with open(paths.GAMES_FILE, encoding="utf-8", newline="") as f:
        names = {row["Game"] for row in csv.DictReader(f, delimiter="\t")}
    assert set(steam_id._other_names()) <= names
