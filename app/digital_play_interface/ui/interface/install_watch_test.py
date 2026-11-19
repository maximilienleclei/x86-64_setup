"""InstallWatcher: game folders appearing / disappearing show up without a restart."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from library.registry import Game
from play import scan, config


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def roots(tmp_path, monkeypatch):
    windows = tmp_path / "drive"  # Drive root that is a Windows platform folder
    windows.mkdir()
    (windows / f"consume#play#digital#content#{scan.WINDOWS}").touch()
    holder = tmp_path / "content"  # Folder of platform folders
    (holder / "19941203 PlayStation").mkdir(parents=True)
    monkeypatch.setattr(scan, "ROOTS", [windows, holder])
    monkeypatch.setattr(scan, "STORAGES", {"main": [windows, holder]})
    monkeypatch.setattr(scan, "save_cache", lambda found: None)
    monkeypatch.setattr(config, "_scanned", {})
    monkeypatch.setattr(config, "_configs", {})
    monkeypatch.setattr(config, "_loaded", True)
    return windows, holder


def _games():
    return [
        Game(id=1, title="Undertale", normalized_title="undertale", system="Windows"),
        Game(id=2, title="Crash Bandicoot", normalized_title="crash bandicoot", system="Beetle PSX HW"),
    ]


def _wait_for(app, updates, check, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if updates and check(updates[-1]):
            return True
        time.sleep(0.02)
    return False


def test_folders_added_and_removed_by_hand(app, roots):
    from ui.interface.install_watch import InstallWatcher
    windows, holder = roots
    watcher = InstallWatcher(_games())
    updates = []
    watcher.updated.connect(updates.append)
    watcher.start()
    try:
        assert _wait_for(app, updates, lambda u: u == {})

        (windows / "Undertale").mkdir()
        assert _wait_for(app, updates, lambda u: "undertale" in u)

        # Inside a platform folder of a folder holding them
        (holder / "19941203 PlayStation" / "Crash Bandicoot.chd").touch()
        assert _wait_for(app, updates, lambda u: "crash bandicoot" in u)

        (windows / "Undertale").rename(windows / "Unrelated Folder")
        assert _wait_for(app, updates, lambda u: "undertale" not in u)
    finally:
        watcher.stop()


def test_new_platform_folder_gets_watched(app, roots):
    from ui.interface.install_watch import InstallWatcher
    windows, holder = roots
    watcher = InstallWatcher(_games())
    updates = []
    watcher.updated.connect(updates.append)
    watcher.start()
    try:
        assert _wait_for(app, updates, lambda u: u == {})
        (holder / scan.WINDOWS).mkdir()
        _wait_for(app, updates, lambda u: False, timeout=1.5)  # Rescanned, now watched
        (holder / scan.WINDOWS / "Undertale").mkdir()
        assert _wait_for(app, updates, lambda u: "undertale" in u)
    finally:
        watcher.stop()


def test_dropbox_folder_scan_finds_games_not_synced_here(app, roots, monkeypatch):
    """Scanning the Dropbox content folder asks Dropbox which game folders it keeps off this machine."""
    from play import dropbox_sync
    from save import dropbox
    from ui.interface import install_watch
    windows, holder = roots
    monkeypatch.setattr(install_watch, "DROPBOX_CONTENT", holder)
    monkeypatch.setattr(dropbox_sync.paths, "DROPBOX_CONTENT", holder)
    excluded = str(holder / "19941203 PlayStation" / "Crash Bandicoot")
    monkeypatch.setattr(dropbox, "command", lambda name, args=None, timeout=5: {"ignore_set": [excluded]})
    watcher = install_watch.InstallWatcher(_games())
    watcher.rescan(wait=True)
    assert dropbox_sync.cloud_path("crash bandicoot") == holder / "19941203 PlayStation" / "Crash Bandicoot"
    assert dropbox_sync.cloud_path("undertale") is None
    watcher.stop()
