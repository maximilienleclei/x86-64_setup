"""SaveWatcher: a game's saves are backed up once they've settled after a change."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from ui.interface import save_watch


def _wait(app, until, seconds=3.0):
    end = time.monotonic() + seconds
    while not until() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def test_settles_after_a_save_not_after_a_log(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    save, log = tmp_path / "slot0.save", tmp_path / "Player.log"
    save.write_text("start")
    log.write_text("")
    monkeypatch.setattr(save_watch, "SETTLE_MS", 200)
    monkeypatch.setattr(save_watch, "find_name", lambda title, steam_id, name: title)
    monkeypatch.setattr(save_watch, "save_files", lambda name: [save, log])
    watcher = save_watch.SaveWatcher()
    settled = []
    watcher.settled.connect(settled.append)
    watcher.start("Game")
    _wait(app, lambda: watcher._watcher is not None)
    log.write_text("lots of logging")  # Not a save
    _wait(app, lambda: settled, 0.5)
    assert settled == []
    save.write_text("progress")
    _wait(app, lambda: settled)
    assert settled == ["Game"]
    tmp = tmp_path / "slot0.save.tmp"  # Saved by replacing the file: still watched after
    tmp.write_text("more progress")
    tmp.rename(save)
    _wait(app, lambda: len(settled) == 2)
    assert settled == ["Game", "Game"]
    watcher.stop()
    save.write_text("after the game")
    _wait(app, lambda: len(settled) == 3, 0.5)
    assert len(settled) == 2
