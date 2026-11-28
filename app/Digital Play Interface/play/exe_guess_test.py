"""Guessing the .exe that starts a Windows game, from its folder and Ludusavi's manifest."""

import json

from play import exe_guess
from play.exe_guess import build_index, guess_exe, load_index

MANIFEST = {
    "12 Orbits": {
        "launch": {
            "<base>/12 orbits.exe": [{"when": [{"os": "windows", "store": "steam"}]}],
            "<base>/12 orbits.x86": [{"when": [{"os": "linux"}]}],
        },
        "steam": {"id": 529950},
    },
    "Mafia": {"launch": {"<base>/Mafia/game.exe": [{}], "<base>/Mafia/setup.exe": [{}]}},
    "Only Linux": {"launch": {"<base>/game.x86_64": [{"when": [{"os": "linux"}]}]}},
}
INDEX = build_index(MANIFEST)


def _files(folder, *names):
    for name in names:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"x")
    return folder


def test_index_keeps_windows_exes_by_steam_id_and_name():
    assert INDEX["steam"] == {"529950": ["12 orbits.exe"]}
    assert INDEX["name"] == {"12orbits": ["12 orbits.exe"], "mafia": ["Mafia/game.exe", "Mafia/setup.exe"]}


def test_listed_exe_found_ignoring_case_by_steam_id(tmp_path):
    folder = _files(tmp_path / "12 orbits", "12 Orbits.EXE", "UnityCrashHandler32.exe")
    assert guess_exe([folder], ["Some Other Name"], 529950, INDEX) == str(folder / "12 Orbits.EXE")


def test_listed_exe_found_deeper_in_the_manifests_order(tmp_path):
    folder = _files(tmp_path / "Mafia", "setup.exe", "Game.exe")
    assert guess_exe([folder], ["Mafia"], None, INDEX) == str(folder / "Game.exe")


def test_unlisted_game_gets_its_likeliest_exe(tmp_path):
    folder = _files(tmp_path / "Dark and Darker", "TavernWorker.exe", "unins000.exe",
                    "DungeonCrawler/Binaries/Win64/DungeonCrawler.exe", "_CommonRedist/DarkAndDarker.exe")
    found = guess_exe([folder], ["Dark and Darker"], None, INDEX)
    assert found == str(folder / "DungeonCrawler/Binaries/Win64/DungeonCrawler.exe")


def test_first_install_folder_with_an_exe(tmp_path):
    incomplete = _files(tmp_path / "a" / "Game", "steamapps/appmanifest.acf")
    complete = _files(tmp_path / "b" / "Game", "Game.exe")
    assert guess_exe([incomplete, complete], ["Game"], None, INDEX) == str(complete / "Game.exe")
    assert guess_exe([incomplete], ["Game"], None, INDEX) is None


def test_index_rebuilt_only_when_the_manifest_changes(tmp_path, monkeypatch):
    manifest, index_file = tmp_path / "manifest.yaml", tmp_path / "index.json"
    manifest.write_text(json.dumps(MANIFEST))  # (JSON is YAML)
    built = []
    real = exe_guess.build_index
    monkeypatch.setattr(exe_guess, "build_index", lambda m: built.append(1) or real(m))
    assert load_index(manifest, index_file)["steam"] == {"529950": ["12 orbits.exe"]}
    assert load_index(manifest, index_file)["steam"] == {"529950": ["12 orbits.exe"]}
    assert len(built) == 1
    assert load_index(tmp_path / "missing.yaml", index_file) == {"steam": {}, "name": {}}


def test_folders_named_in_the_private_skip_list_are_skipped(tmp_path, monkeypatch):
    skip_list = tmp_path / "skip.txt"
    skip_list.write_text("Extras\n\n")
    monkeypatch.setattr(exe_guess, "EXE_GUESS_SKIP_DIRS", skip_list)
    folder = _files(tmp_path / "game", "Game.exe", "extras/Other.exe", "Redist/vc.exe")
    assert exe_guess.exes_under(folder) == [folder / "Game.exe"]
    monkeypatch.setattr(exe_guess, "EXE_GUESS_SKIP_DIRS", tmp_path / "missing.txt")
    assert exe_guess.exes_under(folder) == [folder / "Game.exe", folder / "extras/Other.exe"]
