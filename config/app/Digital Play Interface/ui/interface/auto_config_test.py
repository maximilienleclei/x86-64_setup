"""AutoConfigJob: a Windows game's usable config, else one from its guessed exe."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication

from library.registry import Game
from play.config import LaunchConfig, LaunchType
from ui.interface import auto_config


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def no_steam(monkeypatch):
    """No Steam app ID found by name, no launch entries asked of Steam (the machine's own files and network)."""
    monkeypatch.setattr(auto_config.steam_id, "of", lambda names, folders, index=None: (None, None))
    monkeypatch.setattr(auto_config.steam_launch, "known", lambda app_id: [])


def _result(app, game, folders=()):
    results = []
    job = auto_config.AutoConfigJob(game, list(folders))
    job.done.connect(lambda *args: results.append(args))
    job.start()
    job.join()
    QCoreApplication.sendPostedEvents()
    return results[0]


GAME = Game(id=1, title="12 orbits", normalized_title="12 orbits", name="12 orbits")


def test_usable_config_is_kept(app, tmp_path, monkeypatch):
    exe = tmp_path / "game.exe"
    exe.write_text("")
    kept = LaunchConfig(LaunchType.EXECUTABLE, executable_path=str(exe))
    monkeypatch.setattr(auto_config, "get_config", lambda title: kept)
    assert _result(app, GAME) == (GAME, kept, False, False)  # (Offline: no Steam)


def test_unusable_config_replaced_by_a_guessed_one(app, monkeypatch):
    monkeypatch.setattr(auto_config, "get_config",
                        lambda title: LaunchConfig(LaunchType.EXECUTABLE, executable_path="/gone/game.exe"))
    made = LaunchConfig(LaunchType.EXECUTABLE, executable_path="/x/12 orbits.exe")
    asked = []
    monkeypatch.setattr(auto_config, "guessed_config",
                        lambda title, names, steam_id, folders: asked.append((title, names, folders)) or made)
    assert _result(app, GAME, ["/x"]) == (GAME, made, True, False)
    assert asked == [("12 orbits", ["12 orbits", "12 orbits"], ["/x"])]


def test_nothing_found_or_a_failure_is_none(app, monkeypatch):
    monkeypatch.setattr(auto_config, "get_config", lambda title: None)
    monkeypatch.setattr(auto_config, "guessed_config", lambda *args: None)
    assert _result(app, GAME) == (GAME, None, False, False)
    def fail(*args):
        raise OSError("drive gone")
    monkeypatch.setattr(auto_config, "guessed_config", fail)
    assert _result(app, GAME) == (GAME, None, False, False)


def test_an_online_steam_game_is_told_to_go_through_steam(app, monkeypatch):
    kept = LaunchConfig(LaunchType.EXECUTABLE, steam_app_id=42, executable_path="/x/g.exe")
    monkeypatch.setattr(auto_config, "get_config", lambda title: kept)
    monkeypatch.setattr(auto_config, "is_usable", lambda config: True)
    monkeypatch.setattr(auto_config, "plays_online", lambda game: True)
    asked = []
    monkeypatch.setattr(auto_config, "through_steam", lambda app_id, folders: asked.append((app_id, folders)) or True)
    assert _result(app, GAME, ["/x"]) == (GAME, kept, False, True)
    assert asked == [(42, ["/x"])]
    monkeypatch.setattr(auto_config, "plays_online", lambda game: False)
    assert _result(app, GAME, ["/x"]) == (GAME, kept, False, False)


def test_a_steam_game_not_bought_there_gets_its_app_id(app, tmp_path, monkeypatch):
    exe = tmp_path / "game.exe"
    exe.write_text("")
    kept = LaunchConfig(LaunchType.EXECUTABLE, executable_path=str(exe))
    monkeypatch.setattr(auto_config, "get_config", lambda title: kept)
    monkeypatch.setattr(auto_config.steam_id, "of", lambda names, folders, index=None: (529950, None))
    game, config, made, _ = _result(app, GAME)
    assert config.steam_app_id == 529950 and made  # (Saved with it)


def test_a_proton_game_starts_with_the_newer_upscaler_its_files_call_for(app, tmp_path, monkeypatch):
    folder = tmp_path / "G"
    (folder / "bin").mkdir(parents=True)
    (folder / "bin/g.exe").write_text("")
    (folder / "bin/nvngx_dlss.dll").write_text("")
    kept = LaunchConfig(LaunchType.EXECUTABLE, executable_path=str(folder / "bin/g.exe"), proton_version="P",
                        proton_prefix=str(tmp_path / "prefix"))
    monkeypatch.setattr(auto_config, "get_config", lambda title: kept)
    monkeypatch.setattr(auto_config, "proton_choice", lambda game: auto_config.proton.Choice("P", used="P"))
    for host, online, upscaler in (("legion", True, "dlss"), ("desktop", False, "optiscaler"),
                                   ("desktop", True, None), ("deck", False, None)):
        monkeypatch.setattr("play.storage.this_host", lambda host=host: host)
        monkeypatch.setattr(auto_config, "plays_online", lambda game, online=online: online)
        monkeypatch.setattr(auto_config, "through_steam", lambda app_id, folders: False)
        assert _result(app, GAME, [str(folder)])[1].upscaler == upscaler
