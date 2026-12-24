import sqlite3
import threading
import urllib.parse

import pytest

import paths
from play import proton_sync, storage
from save import proton_drive
from save.proton_drive import ProtonDriveError, SyncStatus, _parse_status

NDS = "consume/play/digital/content/20041121 Nintendo DS"
WINDOWS = "consume/play/digital/content/19851120 Windows"


@pytest.fixture
def drive(tmp_path, monkeypatch):
    """A fake client: its index (the daemon's own tables, in a real database), pin and free (which
    write it), hide and unhide, and a plain folder where a kept file arrives once asked for twice.
    As on every machine, each game of the library starts left out (hidden)."""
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
    db.commit()
    db.close()
    monkeypatch.setattr(paths, "CLOUD_ROOT", root)
    monkeypatch.setattr(paths, "CLOUD_CONTENT", root / "consume/play/digital/content")
    monkeypatch.setattr(proton_drive, "STATE_DB", db_path)
    monkeypatch.setattr(proton_drive, "_index", lambda: sqlite3.connect(db_path))
    monkeypatch.setattr(proton_sync, "POLL_S", 0.01)
    monkeypatch.setattr(paths, "PROTON_DRIVE_CHOSEN", tmp_path / "app/Proton Drive/selection")
    state = {"asked": 0, "refuse": False, "commands": [], "hidden": {f"{NDS}/Rom.nds", f"{WINDOWS}/Game"},
             "downloaded": threading.Event()}

    def protondrive(*args, timeout=60):
        state["commands"].append(args)
        action, path = args[0], args[1].removeprefix("/my-files/")
        if state["refuse"]:
            return ""  # (it may say it can't and exit 0)
        if action in ("hide", "unhide"):
            (state["hidden"].add if action == "hide" else state["hidden"].discard)(path)
            return ""
        with sqlite3.connect(db_path) as db:
            db.execute("INSERT INTO availability VALUES (?, ?, NULL) ON CONFLICT(nodeUid) DO UPDATE SET pin = ?",
                       (path, *(("pinned",) * 2 if action == "pin" else ("unpinned",) * 2)))
        # As the client does, a pin answers once all of it is downloaded (the files arrive as they are followed)
        if action == "pin" and state.get("pin_waits") and not state["downloaded"].wait(5):
            raise ProtonDriveError("Proton Drive didn't answer")
        if action == "pin" and state.get("pin_gives_up"):  # The CLI gave up waiting: the daemon downloads on
            raise ProtonDriveError("The Proton Drive daemon isn't running")
        return ""

    original_files = proton_drive.files

    def files(path):
        found = original_files(path)
        state["asked"] += 1
        if state["asked"] > 2:  # The client has written them by now
            for relative, size in found:
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                (root / relative).write_bytes(b"x" * size)
            state["downloaded"].set()
        return found
    monkeypatch.setattr(proton_drive, "protondrive", protondrive)
    # In Proton Drive, a game left out holds what it always did (the index has nothing below it)
    state["cloud_sizes"] = {f"{WINDOWS}/Game": 7, f"{NDS}/Rom.nds": 5}

    def control(method, route, body=None, timeout=60):
        if route.startswith("/remote/size?"):
            if state.get("daemon_down"):
                raise ProtonDriveError("Proton Drive didn't answer")
            path = urllib.parse.unquote(route.partition("path=")[2])
            if path not in state["cloud_sizes"]:
                raise ProtonDriveError(f"Not in Proton Drive: {path}")
            return {"path": path, "size": state["cloud_sizes"][path]}
        return {"items": [{"path": p, "state": "hidden"} for p in sorted(state["hidden"])]}
    monkeypatch.setattr(proton_drive, "control", control)
    monkeypatch.setattr(proton_drive, "files", files)
    state["content"] = paths.CLOUD_CONTENT
    return state


def _games(content):
    return [("20041121 Nintendo DS", "Rom", str(content / "20041121 Nintendo DS/Rom.nds")),
            ("19851120 Windows", "Game", str(content / "19851120 Windows/Game"))]


def test_cloud_only_games_are_listed_from_the_index(drive):
    assert sorted(proton_sync.scan_content()) == sorted(_games(drive["content"]))


def test_only_games_brought_back_and_kept_are_on_this_machine(drive):
    games = _games(drive["content"])
    assert proton_sync.split(games) == ([], games)  # every game left out
    proton_drive.pin(NDS)  # The whole platform kept, but its game still left out
    assert proton_sync.split(games) == ([], games)
    proton_drive.unhide(f"{NDS}/Rom.nds")
    assert proton_sync.split(games) == (games[:1], games[1:])


def test_no_answer_is_not_an_empty_list(drive, monkeypatch):
    def refuse(*args, **kwargs):
        raise ProtonDriveError("no")
    monkeypatch.setattr(proton_drive, "_index", refuse)
    assert proton_sync.split([]) is None


def test_download_brings_the_game_back_keeps_it_and_waits_for_every_file(drive):
    seen = []
    game = drive["content"] / "19851120 Windows/Game"
    proton_sync.download(game, lambda fraction, text: seen.append(fraction), threading.Event())
    assert drive["commands"][:2] == [("unhide", f"/my-files/{WINDOWS}/Game"), ("pin", f"/my-files/{WINDOWS}/Game")]
    assert (game / "sub/b").stat().st_size == 4
    assert 0 in seen


def test_a_pin_answered_only_once_all_is_here_is_followed_meanwhile(drive):
    # The client answers a pin once the whole game is downloaded, which takes as long as it takes: the download's
    # progress is followed while it is under way, and the game ends kept, never given up on
    drive["pin_waits"] = True
    seen = []
    game = drive["content"] / "19851120 Windows/Game"
    proton_sync.download(game, lambda fraction, text: seen.append(fraction), threading.Event())
    assert (game / "sub/b").stat().st_size == 4
    assert 0 in seen
    assert proton_drive.kept_list() == [f"{WINDOWS}/Game"]


def test_a_pin_whose_answer_was_lost_while_the_client_keeps_the_game_is_followed_to_the_end(drive):
    # The CLI gave up waiting for the answer and said so, while the client had the game kept and downloaded on:
    # the game stays in the machine's list and its download is followed until it is all here
    drive["pin_gives_up"] = True
    game = drive["content"] / "19851120 Windows/Game"
    proton_sync.download(game, lambda *a: None, threading.Event())
    assert (game / "sub/b").stat().st_size == 4
    assert proton_drive.kept_list() == [f"{WINDOWS}/Game"]


def test_a_change_has_no_time_limit(monkeypatch):
    limits = {}

    def protondrive(*args, timeout=60):
        limits[args[0]] = timeout
        return ""
    monkeypatch.setattr(proton_drive, "protondrive", protondrive)
    for change in (proton_drive.pin, proton_drive.unhide, proton_drive.hide, proton_drive.free):
        change("a")
    assert limits == dict.fromkeys(("pin", "unhide", "hide", "free"))


def test_what_choose_files_chose_stays_when_a_game_is_kept_or_released(drive):
    paths.PROTON_DRIVE_CHOSEN.parent.mkdir(parents=True, exist_ok=True)
    paths.PROTON_DRIVE_CHOSEN.write_text("exist\n")
    game = drive["content"] / "19851120 Windows/Game"
    proton_sync.download(game, lambda *a: None, threading.Event())
    assert proton_drive.kept_list() == ["exist", f"{WINDOWS}/Game"]
    proton_sync.unsync(game, lambda *a: None, threading.Event())
    assert proton_drive.kept_list() == ["exist"]


def test_a_kept_game_is_in_the_machines_list_and_a_released_one_is_not(drive):
    game = drive["content"] / "19851120 Windows/Game"
    proton_sync.download(game, lambda *a: None, threading.Event())
    assert proton_drive.kept_list() == [f"{WINDOWS}/Game"]
    proton_sync.unsync(game, lambda *a: None, threading.Event())
    assert proton_drive.kept_list() == []


def test_a_keep_that_failed_leaves_the_list_as_it_was(drive):
    drive["refuse"] = True
    with pytest.raises(storage.JobError):
        proton_sync.download(drive["content"] / "19851120 Windows/Game", lambda *a: None, threading.Event())
    assert proton_drive.kept_list() == []


def test_cancelled_download_is_released(drive):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(storage.Cancelled):
        proton_sync.download(drive["content"] / "19851120 Windows/Game", lambda *a: None, cancel)
    assert drive["commands"][-2:] == [("free", f"/my-files/{WINDOWS}/Game"), ("hide", f"/my-files/{WINDOWS}/Game")]
    assert proton_drive.kept_list() == []


def test_a_pin_that_did_not_happen_is_an_error(drive):
    drive["refuse"] = True
    with pytest.raises(storage.JobError):
        proton_sync.download(drive["content"] / "19851120 Windows/Game", lambda *a: None, threading.Event())


def test_unsync_leaves_it_out_again(drive):
    rom = drive["content"] / "20041121 Nintendo DS/Rom.nds"
    proton_drive.unhide(f"{NDS}/Rom.nds")
    proton_drive.pin(f"{NDS}/Rom.nds")
    proton_sync.unsync(rom, lambda *a: None, threading.Event())
    assert drive["commands"][-2:] == [("free", f"/my-files/{NDS}/Rom.nds"), ("hide", f"/my-files/{NDS}/Rom.nds")]
    assert proton_sync.split(_games(drive["content"]))[0] == []


def test_unsync_refuses_a_game_of_a_kept_platform(drive):
    proton_drive.pin(NDS)
    proton_drive.unhide(f"{NDS}/Rom.nds")
    with pytest.raises(storage.JobError):
        proton_sync.unsync(drive["content"] / "20041121 Nintendo DS/Rom.nds", lambda *a: None, threading.Event())


def test_a_game_left_out_has_its_size_from_proton_drive(drive, monkeypatch):
    monkeypatch.setattr(proton_drive, "files", lambda path: [])  # left out before it was ever listed
    drive["cloud_sizes"][f"{WINDOWS}/Game"] = 12_000_000_000
    assert proton_sync.fetch_size(drive["content"] / "19851120 Windows/Game") == 12_000_000_000
    assert proton_sync.cloud_size(drive["content"] / "19851120 Windows/Game") == 12_000_000_000
    assert drive["hidden"] >= {f"{WINDOWS}/Game"}  # Still left out: nothing was brought back for it


def test_a_game_still_being_uploaded_is_measured_again_later(drive, monkeypatch):
    monkeypatch.setattr(proton_drive, "files", lambda path: [])
    drive["cloud_sizes"][f"{WINDOWS}/Game"] = 0  # Its folder made, nothing in it yet
    assert proton_sync.fetch_size(drive["content"] / "19851120 Windows/Game") is None
    assert not proton_sync.SIZES.known(str(drive["content"] / "19851120 Windows/Game"))


def test_without_the_client_there_is_no_size(drive):
    drive["daemon_down"] = True  # (the index's sum would miss what is below a game left out)
    assert proton_sync.fetch_size(drive["content"] / "19851120 Windows/Game") is None
    assert proton_sync.cloud_size(drive["content"] / "19851120 Windows/Game") is None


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
    ({"loggedIn": True, "state": "idle", "pendingUploads": 1}, SyncStatus.SYNC),  # Seen, waiting to settle
    ({"loggedIn": True, "state": "idle", "pendingUploads": 0}, SyncStatus.OK),
    ({"loggedIn": True, "state": "paused"}, SyncStatus.PAUSED),
    ({"loggedIn": True, "state": "error"}, SyncStatus.ERROR),
    ({"loggedIn": True, "state": "idle", "diskFull": True}, SyncStatus.ERROR),
])
def test_status(answer, status):
    assert _parse_status(answer) == status


def test_busy_paths_are_the_transfers_and_syncing_folders():
    answer = {"activeTransfers": [{"relPath": "consume/play/digital/app/Ludusavi/Game/drive-0/save.dat",
                                   "direction": "upload"}],
              "syncingFolders": ["/consume/play/digital/app/RetroArch/"]}
    busy = proton_drive._busy(answer)
    assert busy.paths == {"consume/play/digital/app/Ludusavi/Game/drive-0/save.dat", "consume/play/digital/app/RetroArch"}
    assert busy.uploads == {"consume/play/digital/app/Ludusavi/Game/drive-0/save.dat"} and not busy.downloads
    assert proton_drive._busy(None) == proton_drive.Busy()
    assert proton_drive.touches("consume/play/digital/app/Ludusavi/Game", busy)  # A file in it
    assert proton_drive.touches("consume/play/digital/app/RetroArch/saves", busy)  # In a folder syncing
    assert not proton_drive.touches("consume/play/digital/app/Ludusavi/Game 2", busy)  # Only a prefix of its name


def _made_here(drive):
    """Game, put in this machine's library and uploaded since: its files here, shown, no mark of its own (the
    drive online-only, as on every machine: the root's mark)."""
    drive["hidden"].discard(f"{WINDOWS}/Game")
    with sqlite3.connect(proton_drive.STATE_DB) as db:
        db.execute("INSERT INTO remote_nodes VALUES ('', NULL, '', '', 'folder', 0, 0, NULL)")
        db.execute("INSERT INTO availability VALUES ('', 'unpinned', NULL)")
    game = drive["content"] / "19851120 Windows/Game"
    (game / "sub").mkdir(parents=True)
    (game / "a").write_bytes(b"xxx")
    return game


def test_a_game_made_on_this_machine_is_on_it_and_marked_kept(drive, monkeypatch):
    monkeypatch.setattr(proton_sync, "_keeping", set())
    game = _made_here(drive)
    games = _games(drive["content"])
    assert proton_sync.split(games) == (games[1:], games[:1])  # Here (the DS game: online-only, not on disk)
    assert proton_sync.keep_made_here(games) == [game]
    proton_sync._keeping.clear()
    import time
    end = time.monotonic() + 5
    while time.monotonic() < end and not proton_sync._kept_here(game, *proton_sync._state()):
        time.sleep(0.01)
    assert proton_sync._kept_here(game, *proton_sync._state())  # Pinned
    assert f"{WINDOWS}/Game" in proton_drive.kept_list()  # The machine's choice: the selection keeps it
    assert proton_sync.keep_made_here(games) == []  # Kept now: nothing more to do


def test_a_released_game_is_never_kept_again_whatever_its_folder_still_holds(drive, monkeypatch):
    """Unsynced: its own mark (online-only); what the client couldn't remove (a file only on this computer) stays."""
    monkeypatch.setattr(proton_sync, "_keeping", set())
    game = _made_here(drive)
    proton_drive.free(f"{WINDOWS}/Game")
    games = _games(drive["content"])
    assert proton_sync.split(games) == ([], games)
    assert proton_sync.keep_made_here(games) == []
    assert game.exists()


def test_a_game_not_uploaded_yet_is_here_and_left_to_the_client(drive, monkeypatch):
    monkeypatch.setattr(proton_sync, "_keeping", set())
    new = drive["content"] / "19851120 Windows/New"
    new.mkdir(parents=True)
    games = [("19851120 Windows", "New", str(new))]
    assert proton_sync.split(games) == (games, [])
    assert proton_sync.keep_made_here(games) == []  # Marked once it is in the cloud
