"""For every test: none of the personal hooks in data/hooks/ runs (a storage test
installs a fake game, which would call after_install), the list of online games
is a temporary one (a window test may press the wifi button), and so are the log
files (a game-runner test starts fake games); Proton Drive is never asked
anything (its list of what is kept here is the real one); steamcmd's home is a temporary one, and steamcmd never runs;
a started game holds no inhibition of the desktop's idle and sleep, and is not
recorded as the running game (the TV's display profile reads that); this machine's
game sizes are a temporary file, the real drives are never walked for its status, no other
machine is asked anything (ssh) nor listed (only those a test gives); this machine's
qBittorrent is never reached (no password to log in with), nor its saved torrents, nor its move notes;
the USB SSD's Windows is never looked at, nor the machine restarted; this machine's choices in Proton Drive
(its selection) are a temporary file, and so is what it found of its Rewired games and Ludusavi's config."""

import pytest


@pytest.fixture(autouse=True)
def _no_personal_side_effects(tmp_path, monkeypatch):
    monkeypatch.setattr("play.hooks.HOOKS_DIR", tmp_path / "no-hooks")
    monkeypatch.setattr("play.online.ONLINE_GAMES", tmp_path / "online.json")
    monkeypatch.setattr("play.online._online", None)
    monkeypatch.setattr("paths.PROTON_GAMES", tmp_path / "proton-games.json")
    monkeypatch.setattr("paths.PLAYER_SUGGESTIONS", tmp_path / "player_suggestions.json")
    monkeypatch.setattr("ui.interface.proton.ProtonService.start", lambda self: None)  # Nothing asked of ProtonDB
    monkeypatch.setattr("play.proton_install.install", lambda tag: False)
    monkeypatch.setattr("paths.PROTON_VERSIONS", tmp_path / "proton-versions")  # No build (a test makes its own)
    monkeypatch.setattr("log_files.LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr("save.ludusavi.LUDUSAVI_CONFIG_PATH", tmp_path / "ludusavi" / "config.yaml")
    monkeypatch.setattr("play.rewired.CACHE", tmp_path / "rewired.json")  # (What this machine's games need)

    def no_proton(*args, **kwargs):
        from save.proton_drive import ProtonDriveError
        raise ProtonDriveError("Not in test")
    for name in ("protondrive", "control", "_index", "_status_answer", "_status_stream"):
        monkeypatch.setattr(f"save.proton_drive.{name}", no_proton)
    monkeypatch.setattr("play.proton_sync._cloud_only", {})
    monkeypatch.setattr("play.proton_sync._keeping", set())  # Games made here: none asked by another test
    monkeypatch.setattr("paths.PROTON_DRIVE_CHOSEN", tmp_path / "proton-drive-selection")  # Not this machine's choices
    from play.storage import SizeCache
    monkeypatch.setattr("play.proton_sync.SIZES", SizeCache(tmp_path / "proton_sizes.json"))
    monkeypatch.setattr("play.storage.STEAM_SIZES", SizeCache(tmp_path / "steam_sizes.json"))
    monkeypatch.setattr("play.qbittorrent.SIZES", SizeCache(tmp_path / "torrent_sizes.json"))
    monkeypatch.setattr("paths.QBITTORRENT_PASSWORD", tmp_path / "no-qbittorrent-password")  # connect(): None
    monkeypatch.setattr("paths.QBITTORRENT_STATE", tmp_path / "qbittorrent-state")  # Not Proton Drive's BT_backup
    monkeypatch.setattr("paths.QBITTORRENT_MOVES", tmp_path / "qbittorrent-moves")  # Not the real notes
    monkeypatch.setattr("paths.STEAMCMD_HOME", tmp_path / "steamcmd-home")  # Not the real logins
    monkeypatch.setattr("play.storage.steamcmd", lambda: None)  # Nor the real steamcmd (a size sweep would ask it)
    monkeypatch.setattr("play.launch.INHIBIT", ("no-inhibit-in-tests",))  # Not found: games start bare
    monkeypatch.setattr("paths.RUNNING_GAME", tmp_path / "running-game.pid")  # Not the TV's
    monkeypatch.setattr("play.other_system.windows_games", lambda: None)  # The real Windows isn't mounted
    monkeypatch.setattr("play.other_system.restart", lambda target: "Not in test")
    monkeypatch.setattr("play.devices.SIZES_FILE", tmp_path / "game_sizes.json")  # Not this machine's
    monkeypatch.setattr("play.devices.ask", lambda host: None)  # No ssh
    monkeypatch.setattr("play.devices.hosts", lambda: ())  # No other machine's row unless a test gives it
    monkeypatch.setattr("play.devices._live", {})  # What the others said: none from another test
    monkeypatch.setattr("play.devices.ONLINE", set())
    monkeypatch.setattr("play.devices.DIRECT", set())  # None over a cable (refresh_online() asks none: no hosts)
    monkeypatch.setattr("play.devices._games", [])  # No library: set_games() of another test
    monkeypatch.setattr("play.devices._matched", ((), {}, {}))
    monkeypatch.setattr("play.devices._drives", lambda known, measured: ())  # The real drives aren't walked (HDDs)


@pytest.fixture(autouse=True)
def _keys_the_last_input():
    """Every test starts as the app does: the controller's focus shown (ui/input/input_mode.py), its
    pointer never hidden (a test that uses the mouse switches to it, and that would carry on)."""
    from ui.input.input_mode import mode
    mode.keys = True
    yield
    mode.use_mouse()  # (Gives back a hidden pointer)
    mode.keys = True
