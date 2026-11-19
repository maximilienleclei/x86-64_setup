import threading
from pathlib import Path

import pytest

from play import dropbox_sync
from play.storage import Cancelled
from save import dropbox


class FakeDropbox:
    """The daemon: its selective sync list; including a folder makes it (downloaded),
    excluding one removes it."""

    def __init__(self, excluded):
        self.excluded = set(excluded)
        self.commands = []

    def __call__(self, name, args=None, timeout=5):
        self.commands.append((name, args))
        if name == "get_ignore_set":
            return {"ignore_set": sorted(self.excluded)}
        if name == "ignore_set_remove":
            for p in args["paths"]:
                self.excluded.discard(p)
                (Path(p) / "game.exe").parent.mkdir(parents=True, exist_ok=True)
                (Path(p) / "game.exe").write_bytes(b"x" * 10)
            return {}
        if name == "ignore_set_add":
            for p in args["paths"]:
                self.excluded.add(p)
                import shutil
                shutil.rmtree(p, ignore_errors=True)
            return {}
        if name == "icon_overlay_file_status":
            return {"status": ["up to date"]}
        raise AssertionError(name)


@pytest.fixture
def content(tmp_path, monkeypatch):
    content = tmp_path / "content"
    (content / "19851120 Windows").mkdir(parents=True)
    monkeypatch.setattr(dropbox_sync.paths, "DROPBOX_CONTENT", content)
    monkeypatch.setattr(dropbox_sync, "POLL_S", 0.01)
    return content


def test_excluded_game_folders(content, monkeypatch):
    win = content / "19851120 Windows"
    fake = FakeDropbox([str(win / "RimWorld"), str(content / "19941203 PlayStation"),
                        str(content / "19941203 PlayStation" / "Ape Escape"), str(content.parent / "other")])
    monkeypatch.setattr(dropbox, "command", fake)
    # Only games one by one (a whole platform folder hides its games), only in the content folder
    assert dropbox_sync.excluded_entries() == [("19851120 Windows", "RimWorld", str(win / "RimWorld"))]


def test_dropbox_not_running():
    assert dropbox_sync.excluded_entries() is None  # (conftest: no daemon in tests)


def test_download_and_unsync(content, monkeypatch):
    game = content / "19851120 Windows" / "RimWorld"
    fake = FakeDropbox([str(game)])
    monkeypatch.setattr(dropbox, "command", fake)
    texts = []
    dropbox_sync.download(game, lambda f, t: texts.append(t), threading.Event())
    assert (game / "game.exe").exists() and str(game) not in fake.excluded
    assert "Downloading from Dropbox: 10 B" in texts
    dropbox_sync.unsync(game, lambda f, t: None, threading.Event())
    assert not game.exists() and str(game) in fake.excluded


def test_cancelled_download_is_excluded_again(content, monkeypatch):
    game = content / "19851120 Windows" / "RimWorld"
    fake = FakeDropbox([str(game)])
    monkeypatch.setattr(dropbox, "command", fake)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(Cancelled):
        dropbox_sync.download(game, lambda f, t: None, cancel)
    assert not game.exists() and str(game) in fake.excluded


def test_cloud_only_titles():
    dropbox_sync.set_cloud_only({"rimworld": [("19851120 Windows", "/x/RimWorld")]})
    assert dropbox_sync.cloud_path("rimworld") == Path("/x/RimWorld")
    assert dropbox_sync.cloud_path("other") is None
