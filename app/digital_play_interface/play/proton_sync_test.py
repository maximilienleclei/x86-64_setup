import sqlite3
import threading

import pytest

import paths
from play import proton_sync, storage
from save import proton_drive
from save.proton_drive import ProtonDriveError, SyncStatus, _parse_status

NDS = "consume/play/digital/content/20041121 Nintendo DS"
WINDOWS = "consume/play/digital/content/19851120 Windows"


@pytest.fixture
def drive(tmp_path, monkeypatch):
    """A fake client: its index (the daemon's own tables, in a real database), pin and free
    (which write it), and a plain folder where a kept file arrives once asked for twice."""
    root = tmp_path / "Proton Drive"
    (root / "consume").mkdir(parents=True)
    db_path = tmp_path / "ubuntu-sync-state.sqlite"
    db = sqlite3.connect(db_path)
    db.execute("CREATE TABLE remote_nodes (uid TEXT PRIMARY KEY, parentUid TEXT, relPath TEXT NOT NULL UNIQUE,"
               " name TEXT NOT NULL, type TEXT NOT NULL, size INTEGER NOT NULL, mtimeMs INTEGER NOT NULL, sha1 TEXT)")
    db.execute("CREATE TABLE availability (nodeUid TEXT PRIMARY KEY, pin TEXT, hide TEXT)")
    nodes = {"consume": 0, "consume/play": 0, "consume/play/digital": 0, "consume/play/digital/content": 0,
             NDS: 0, f"{NDS}/Rom.nds": 5, WINDOWS: 0, f"{WINDOWS}/Game": 0, f"{WINDOWS}/Game/a": 3,
             f"{WINDOWS}/Game/sub": 0, f"{WINDOWS}/Game/sub/b": 4}
    for rel, size in nodes.items():
        parent = rel.rpartition("/")[0]
        kind = "file" if size else "folder"
        db.execute("INSERT INTO remote_nodes VALUES (?, ?, ?, ?, ?, ?, 0, NULL)",
                   (rel, parent or "root", rel, rel.rpartition("/")[2], kind, size))
    # As on every machine: the content folder online-only
    db.execute("INSERT INTO availability VALUES ('consume/play/digital/content', 'unpinned', NULL)")
    db.commit()
    db.close()
    monkeypatch.setattr(paths, "CLOUD_ROOT", root)
    monkeypatch.setattr(paths, "CLOUD_CONTENT", root / "consume/play/digital/content")
    monkeypatch.setattr(proton_drive, "STATE_DB", db_path)
    monkeypatch.setattr(proton_drive, "_index", lambda: sqlite3.connect(db_path))
    monkeypatch.setattr(proton_sync, "POLL_S", 0.01)
    state = {"asked": 0, "refuse": False, "commands": []}

    def protondrive(*args, timeout=60):
        state["commands"].append(args)
        action, path = args[0], args[1].removeprefix("/my-files/")
        if state["refuse"]:
            return ""  # (it may say it can't and exit 0)
        with sqlite3.connect(db_path) as db:
            db.execute("INSERT INTO availability VALUES (?, ?, NULL) ON CONFLICT(nodeUid) DO UPDATE SET pin = ?",
                       (path, *(("pinned",) * 2 if action == "pin" else ("unpinned",) * 2)))
        return ""

    original_files = proton_drive.files

    def files(path):
        found = original_files(path)
        state["asked"] += 1
        if state["asked"] > 2:  # The client has written them by now
            for relative, size in found:
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                (root / relative).write_bytes(b"x" * size)
        return found
    monkeypatch.setattr(proton_drive, "protondrive", protondrive)
    monkeypatch.setattr(proton_drive, "files", files)
    state["content"] = paths.CLOUD_CONTENT
    return state


def _games(content):
    return [("20041121 Nintendo DS", "Rom", str(content / "20041121 Nintendo DS/Rom.nds")),
            ("19851120 Windows", "Game", str(content / "19851120 Windows/Game"))]


def test_cloud_only_games_are_listed_from_the_index(drive):
    assert sorted(proton_sync.scan_content()) == sorted(_games(drive["content"]))


def test_only_kept_games_are_on_this_machine(drive):
    games = _games(drive["content"])
    assert proton_sync.split(games) == ([], games)
    proton_drive.pin(NDS)  # The whole platform
    assert proton_sync.split(games) == (games[:1], games[1:])


def test_no_answer_is_not_an_empty_list(drive, monkeypatch):
    def refuse(*args, **kwargs):
        raise ProtonDriveError("no")
    monkeypatch.setattr(proton_drive, "_index", refuse)
    assert proton_sync.split([]) is None


def test_download_keeps_the_game_and_waits_for_every_file(drive):
    seen = []
    game = drive["content"] / "19851120 Windows/Game"
    proton_sync.download(game, lambda fraction, text: seen.append(fraction), threading.Event())
    assert ("pin", f"/my-files/{WINDOWS}/Game") in drive["commands"]
    assert (game / "sub/b").stat().st_size == 4
    assert 0 in seen


def test_cancelled_download_is_released(drive):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(storage.Cancelled):
        proton_sync.download(drive["content"] / "19851120 Windows/Game", lambda *a: None, cancel)
    assert drive["commands"][-1] == ("free", f"/my-files/{WINDOWS}/Game")


def test_a_pin_that_did_not_happen_is_an_error(drive):
    drive["refuse"] = True
    with pytest.raises(storage.JobError):
        proton_sync.download(drive["content"] / "19851120 Windows/Game", lambda *a: None, threading.Event())


def test_unsync_makes_it_online_only(drive):
    rom = drive["content"] / "20041121 Nintendo DS/Rom.nds"
    proton_drive.pin(f"{NDS}/Rom.nds")
    proton_sync.unsync(rom, lambda *a: None, threading.Event())
    assert drive["commands"][-1] == ("free", f"/my-files/{NDS}/Rom.nds")
    assert proton_sync.split(_games(drive["content"]))[0] == []


def test_unsync_refuses_a_game_of_a_kept_platform(drive):
    proton_drive.pin(NDS)
    with pytest.raises(storage.JobError):
        proton_sync.unsync(drive["content"] / "20041121 Nintendo DS/Rom.nds", lambda *a: None, threading.Event())


def test_size_comes_from_the_index(drive):
    assert proton_sync.fetch_size(drive["content"] / "19851120 Windows/Game") == 7


def test_content_is_not_scanned_before_proton_drive_is_ready(drive, tmp_path):
    (tmp_path / "Proton Drive/consume").rmdir()
    assert proton_sync.scan_content() == []


def test_kept_follows_the_nearest_mark():
    flags = {"a": False, "a/b": True}
    assert proton_drive.kept("a/b/c", flags)
    assert not proton_drive.kept("a/x", flags)
    assert proton_drive.kept("z", flags)  # The first sync keeps the whole drive


@pytest.mark.parametrize("answer, status", [
    (None, SyncStatus.OFFLINE),
    ({"loggedIn": False, "state": "unauthenticated"}, SyncStatus.ERROR),
    ({"loggedIn": True, "state": "idle"}, SyncStatus.OK),
    ({"loggedIn": True, "state": "syncing"}, SyncStatus.SYNC),
    ({"loggedIn": True, "state": "idle", "activeTransfers": [{}]}, SyncStatus.SYNC),
    ({"loggedIn": True, "state": "paused"}, SyncStatus.PAUSED),
    ({"loggedIn": True, "state": "error"}, SyncStatus.ERROR),
    ({"loggedIn": True, "state": "idle", "diskFull": True}, SyncStatus.ERROR),
])
def test_status(answer, status):
    assert _parse_status(answer) == status
