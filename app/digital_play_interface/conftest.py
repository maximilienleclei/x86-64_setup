"""For every test: none of the personal hooks in data/hooks/ runs (a storage test
installs a fake game, which would call after_install), the list of online games
is a temporary one (a window test may press the wifi button), and so are the log
files (a game-runner test starts fake games); the Dropbox daemon is never asked
anything (its selective sync is the real one), and its web API's token isn't kept
from one test to the next; steamcmd's home is a temporary one."""

import pytest


@pytest.fixture(autouse=True)
def _no_personal_side_effects(tmp_path, monkeypatch):
    monkeypatch.setattr("play.hooks.HOOKS_DIR", tmp_path / "no-hooks")
    monkeypatch.setattr("play.online.ONLINE_GAMES", tmp_path / "online.json")
    monkeypatch.setattr("play.online._online", None)
    monkeypatch.setattr("log_files.LOG_DIR", tmp_path / "logs")

    def no_dropbox(*args, **kwargs):
        from save.dropbox import DropboxError
        raise DropboxError("Not in tests")
    monkeypatch.setattr("save.dropbox.command", no_dropbox)
    monkeypatch.setattr("play.dropbox_sync._cloud_only", {})
    monkeypatch.setattr("play.dropbox_sync._listings", {})
    monkeypatch.setattr("play.dropbox_sync.LISTINGS_FILE", tmp_path / "dropbox_listings.json")
    from play.storage import SizeCache
    monkeypatch.setattr("play.dropbox_sync.SIZES", SizeCache(tmp_path / "dropbox_sizes.json"))
    monkeypatch.setattr("play.storage.STEAM_SIZES", SizeCache(tmp_path / "steam_sizes.json"))
    monkeypatch.setattr("play.storage._api_token", None)
    monkeypatch.setattr("paths.DROPBOX_TOKEN_FILE", tmp_path / "no-dropbox-token")  # No web API
    monkeypatch.setattr("paths.STEAMCMD_HOME", tmp_path / "steamcmd-home")  # Not the real logins
