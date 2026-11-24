import threading
from pathlib import Path

import pytest

import paths
from play import proton_sync, storage
from save import proton_drive
from save.proton_drive import ProtonDriveError, SyncStatus, _parse_status


@pytest.fixture
def drive(tmp_path, monkeypatch):
    """A fake pdfs: pins, and files that are here once asked for twice."""
    content = tmp_path / "Proton Drive/consume/play/digital/content"
    (content / "20041121 Nintendo DS").mkdir(parents=True)
    (content / "19851120 Windows/Game/sub").mkdir(parents=True)
    (content / "20041121 Nintendo DS/Rom.nds").write_bytes(b"12345")
    (content / "19851120 Windows/Game/a").write_bytes(b"123")
    (content / "19851120 Windows/Game/sub/b").write_bytes(b"4567")
    monkeypatch.setattr(paths, "CLOUD_ROOT", tmp_path / "Proton Drive")
    monkeypatch.setattr(paths, "CLOUD_CONTENT", content)
    monkeypatch.setattr(proton_sync, "POLL_S", 0.01)
    state = {"pins": set(), "asked": 0, "refuse": False}

    def pdfs(*args, timeout=60):
        if args[0] == "pin" and not state["refuse"]:
            state["pins"].add(args[1])
        elif args[0] == "unpin":
            state["pins"].discard(args[1])
        return ""  # (pdfs may say it can't and exit 0)

    def query(*args, timeout=60):
        if args[0] == "pins":
            return {"pins": [{"path": str(Path(p).relative_to(paths.CLOUD_ROOT))} for p in state["pins"]]}
        assert args[0] == "ls"
        state["asked"] += 1
        return {"entries": [{"name": p.name, "is_dir": p.is_dir(), "size": p.stat().st_size,
                             "cached": state["asked"] > 4} for p in Path(args[1]).iterdir()]}
    monkeypatch.setattr(proton_drive, "pdfs", pdfs)
    monkeypatch.setattr(proton_drive, "query", query)
    state["content"] = content
    return state


def test_only_kept_games_are_on_this_machine(drive):
    content = drive["content"]
    games = [("20041121 Nintendo DS", "Rom", str(content / "20041121 Nintendo DS/Rom.nds")),
             ("19851120 Windows", "Game", str(content / "19851120 Windows/Game"))]
    assert proton_sync.split(games) == ([], games)
    drive["pins"].add(str(content / "20041121 Nintendo DS"))  # The whole platform
    assert proton_sync.split(games) == (games[:1], games[1:])


def test_no_answer_is_not_an_empty_list(drive, monkeypatch):
    def refuse(*args, **kwargs):
        raise ProtonDriveError("no")
    monkeypatch.setattr(proton_drive, "query", refuse)
    assert proton_sync.split([]) is None


def test_download_waits_for_every_file(drive):
    seen = []
    game = drive["content"] / "19851120 Windows/Game"
    proton_sync.download(game, lambda fraction, text: seen.append(fraction), threading.Event())
    assert str(game) in drive["pins"]
    assert 0 in seen and drive["asked"] > 4


def test_cancelled_download_is_released(drive):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(storage.Cancelled):
        proton_sync.download(drive["content"] / "19851120 Windows/Game", lambda *a: None, cancel)
    assert not drive["pins"]


def test_a_pin_that_did_not_happen_is_an_error(drive):
    drive["refuse"] = True
    with pytest.raises(storage.JobError):
        proton_sync.download(drive["content"] / "19851120 Windows/Game", lambda *a: None, threading.Event())


def test_unsync_never_touches_the_files(drive):
    rom = drive["content"] / "20041121 Nintendo DS/Rom.nds"
    drive["pins"].add(str(rom))
    proton_sync.unsync(rom, lambda *a: None, threading.Event())
    assert not drive["pins"] and rom.exists()


def test_unsync_refuses_a_game_of_a_kept_platform(drive):
    drive["pins"].add(str(drive["content"] / "20041121 Nintendo DS"))
    with pytest.raises(storage.JobError):
        proton_sync.unsync(drive["content"] / "20041121 Nintendo DS/Rom.nds", lambda *a: None, threading.Event())


def test_unmounted_content_is_not_scanned(drive):
    assert proton_sync.scan_content() == []


@pytest.mark.parametrize("mount, status", [
    (None, SyncStatus.OFFLINE),
    ({"online": False}, SyncStatus.OFFLINE),
    ({"online": True}, SyncStatus.OK),
    ({"online": True, "pending_uploads": 2}, SyncStatus.SYNC),
    ({"online": True, "paused": True, "pending_uploads": 2}, SyncStatus.PAUSED),
    ({"online": True, "parked_uploads": 1}, SyncStatus.ERROR),
    ({"session_expired": True}, SyncStatus.ERROR),
])
def test_status(mount, status):
    assert _parse_status({"mount": mount}) == status
