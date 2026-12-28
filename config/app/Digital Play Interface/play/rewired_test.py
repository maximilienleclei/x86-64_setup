"""Rewired games: every player, not 4 (their settings switched before they start), their pads then in reverse."""

from play import launch, rewired
from play.config import LaunchConfig, LaunchType


def _game(tmp_path, rewired_inside=True):
    game = tmp_path / "Game"
    (game / "Game_Data/Managed").mkdir(parents=True)
    if rewired_inside:
        (game / "Game_Data/Managed/Rewired_Core.dll").write_bytes(b"MZ")
    (game / "Game_Data/level0").write_bytes(b"no settings here")
    return game


def test_a_game_without_rewired_is_left_as_it_is(tmp_path, monkeypatch):
    game = _game(tmp_path, rewired_inside=False)
    monkeypatch.setattr(rewired, "switch", lambda data: (_ for _ in ()).throw(AssertionError("read")))
    assert rewired.prepare(game) is False
    assert not rewired.CACHE.exists()


def test_what_was_found_is_kept_until_the_file_changes(tmp_path, monkeypatch):
    game = _game(tmp_path)
    level = game / "Game_Data/level0"
    reads = []
    monkeypatch.setattr(rewired, "switch", lambda data: reads.append(data) or (level, True))
    assert rewired.prepare(game) is True
    assert rewired.prepare(game) is True
    assert len(reads) == 1  # (The second, from what was kept)
    assert rewired.pads_reversed(game) is True
    level.write_bytes(b"an update put it back")
    monkeypatch.setattr(rewired, "switch", lambda data: reads.append(data) or None)
    assert rewired.prepare(game) is False
    assert len(reads) == 2
    assert rewired.pads_reversed(game) is False


def test_a_rewired_game_whose_settings_arent_found_isnt_read_again(tmp_path, monkeypatch):
    game = _game(tmp_path)
    reads = []
    monkeypatch.setattr(rewired, "switch", lambda data: reads.append(data) or None)
    assert rewired.prepare(game) is False
    assert rewired.prepare(game) is False
    assert len(reads) == 1


def test_a_failure_never_stops_the_game(tmp_path, monkeypatch):
    game = _game(tmp_path)
    monkeypatch.setattr(rewired, "switch", lambda data: 1 / 0)
    assert rewired.prepare(game) is False


def test_its_command_asks_for_the_pads_in_reverse(tmp_path, monkeypatch):
    game = _game(tmp_path)
    monkeypatch.setattr(rewired, "switch", lambda data: (game / "Game_Data/level0", True))
    rewired.prepare(game)
    config = LaunchConfig(LaunchType.EXECUTABLE, steam_app_id=1, executable_path=str(game / "Game.exe"))
    monkeypatch.setattr(launch, "get_config", lambda title: config)
    monkeypatch.setattr(launch, "get_install_locations", lambda title: [("19851120 Windows", str(game))])
    monkeypatch.setattr(LaunchConfig, "get_command", lambda self, folder=None, online=False, steam=False: "GAME")
    assert launch.game_command("g") == f"export {rewired.PAD_ORDER_ENV}=reversed; GAME"
    assert rewired.pads_reversed(None) is False


def test_its_settings_take_windows_gaming_input_else_leave_xinput_only():
    settings, windows = {"useXInput": 1}, {"useWindowsGamingInput": 0}
    assert rewired.choose(settings, windows) is True
    assert (settings["useXInput"], windows["useWindowsGamingInput"]) == (0, 1)
    settings, windows = {"useXInput": 1}, {"joystickRefreshRate": 240}  # A Rewired before Windows.Gaming.Input
    assert rewired.choose(settings, windows) is False
    assert settings["useXInput"] == 0 and "useWindowsGamingInput" not in windows
    assert rewired.choose({}, {}) is None
