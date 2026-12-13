import json
from pathlib import Path

from play import qbittorrent


def test_record_move_writes_one_note_per_move(tmp_path):
    moves = tmp_path / "moves"
    first = qbittorrent.record_move(Path("/a/Game"), Path("/b/Game"), moves)
    second = qbittorrent.record_move(Path("/b/Game"), Path("/c/Game"), moves)
    assert first != second and sorted(moves.glob("*.json")) == [first, second]  # Oldest first by name
    assert json.loads(first.read_text()) == {"src": "/a/Game", "dest": "/b/Game"}
    assert not list(moves.glob(".*"))  # No half-written note left


def test_record_move_never_fails_the_move(tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("")
    assert qbittorrent.record_move(Path("/a"), Path("/b"), blocked / "moves") is None


def test_record_delete_points_at_the_copy_left(tmp_path):
    moves = tmp_path / "moves"
    note = qbittorrent.record_delete(Path("/a/Game"), [Path("/b/Game")], moves)
    assert json.loads(note.read_text()) == {"src": "/a/Game", "dest": "/b/Game"}
    assert qbittorrent.record_delete(Path("/b/Game"), [], moves) is None  # The last copy: nothing to follow
    # Several left: to the first (only a torrent that had the deleted copy follows it)
    note = qbittorrent.record_delete(Path("/a/Game"), [Path("/b/Game"), Path("/c/Game")], moves)
    assert json.loads(note.read_text()) == {"src": "/a/Game", "dest": "/b/Game"}


# --- Download ---

import threading  # noqa: E402

import pytest  # noqa: E402

import paths  # noqa: E402
from play import bencode, storage  # noqa: E402

H1, H2 = "a" * 40, "b" * 40
ARCADE = "19711101 Arcade"


def test_bencode_round_trip():
    value = {b"name": b"Pikmin 4", b"file_priority": [1, 0], b"mapped_files": [b"Pikmin 4.nsp"], b"n": {b"x": -3}}
    data = bencode.encode(value)
    assert data.startswith(b"d") and bencode.decode(data) == value
    with pytest.raises(bencode.BencodeError):
        bencode.decode(data + b"x")


def _resume(names: list[str], save: str, **more) -> dict:
    return {b"mapped_files": [n.encode() for n in names], b"file_priority": [1] * len(names), b"pieces": b"\x01" * 4,
            b"piece_priority": b"\x01" * 4, b"paused": 1, b"auto_managed": 0, b"total_uploaded": 99,
            b"qBt-savePath": save.encode(), b"save_path": save.encode(), b"qBt-downloadPath": b"", **more}


def test_a_ported_fastresume_downloads_into_the_hidden_folder_and_never_an_extra(tmp_path):
    resume = _resume(["Game/game.exe", "zZzZz/Game/crack.exe"], "/desktop/path")
    save = tmp_path / "19851120 Windows"
    hidden = qbittorrent.hidden_folder(save, H1)
    d = qbittorrent.ported(resume, save, hidden)
    assert b"pieces" not in d and b"piece_priority" not in d  # It checks and downloads: nothing of the desktop's
    assert d[b"qBt-savePath"] == str(save).encode() and d[b"qBt-downloadPath"] == d[b"save_path"] == str(hidden).encode()
    assert hidden.parent == save and hidden.name.startswith(".")  # Hidden: never shows as a game
    assert d[b"file_priority"] == [1, 0] and (d[b"paused"], d[b"auto_managed"]) == (0, 1)
    assert d[b"total_uploaded"] == 0 and qbittorrent.ported(resume, save, hidden, keep_stats=True)[b"total_uploaded"] == 99
    assert d[b"mapped_files"] == resume[b"mapped_files"]  # The desktop's layout


def test_a_pack_of_platform_folders_is_saved_where_the_platform_folders_are(tmp_path):
    pack = [f"{ARCADE}/dkong.zip", "19981127 Sega Dreamcast/mvsc2.zip", "zZzZz/MAME/2spicy.zip"]
    assert qbittorrent.is_pack(pack) and not qbittorrent.is_pack(["Game/game.exe", "zZzZz/Game/x"])
    assert qbittorrent.save_path(tmp_path / ARCADE, pack) == tmp_path
    assert qbittorrent.save_path(tmp_path / "19851120 Windows", ["Game/game.exe"]) == tmp_path / "19851120 Windows"
    with pytest.raises(storage.JobError):  # A drive that is itself a platform folder holds no others
        qbittorrent.save_path(tmp_path / "NVMe_SSD_1000GB", pack)


def test_torrents_go_in_groups(tmp_path):
    groups = tmp_path / "groups.json"
    groups.write_text(f'[["{H2}", "{H1}"]]')
    assert qbittorrent.group(H1, groups) == [H1, H2] and qbittorrent.group("c" * 40, groups) == ["c" * 40]


class FakeClient:
    """qBittorrent: each look at the torrents, a step further (downloading, moving, done)."""

    def __init__(self, saves: dict):
        self.saves, self.calls, self.looks = saves, [], 0

    def call(self, route, **fields):
        self.calls.append((route, fields))
        return ""

    def torrents(self, hashes):
        self.looks += 1
        out = {}
        for h in hashes:
            save = self.saves[h]
            where = qbittorrent.hidden_folder(save, h) if self.looks < 3 else save
            state, progress = [("downloading", 0.5), ("moving", 1.0), ("stalledUP", 1.0)][min(self.looks, 3) - 1]
            out[h] = {"name": h[:4], "state": state, "progress": progress, "completed": int(progress * 10), "size": 10,
                      "dlspeed": 5, "content_path": str(where / "Game")}
        return out


def test_a_download_ports_another_machines_torrent_and_follows_it_until_in_place(tmp_path, monkeypatch):
    state = tmp_path / "qBittorrent"
    (state / "desktop").mkdir(parents=True)
    (state / "desktop" / f"{H1}.torrent").write_bytes(b"d4:infod4:name4:Gameee")
    (state / "desktop" / f"{H1}.fastresume").write_bytes(bencode.encode(_resume(["Game/game.exe"], "/x")))
    monkeypatch.setattr(paths, "QBITTORRENT_STATE", state)
    monkeypatch.setattr(storage, "this_host", lambda: "legion")
    monkeypatch.setattr(qbittorrent, "POLL_S", 0)
    place = tmp_path / "content" / "19851120 Windows"
    client = FakeClient({H1: place})
    started = []
    monkeypatch.setattr(qbittorrent, "connect", lambda: None)  # Not running: nothing to close
    monkeypatch.setattr(qbittorrent, "start", lambda p, c: started.append(True) or client)
    texts = []
    qbittorrent.download([H1], place, lambda f, t: texts.append(t), threading.Event())
    own = bencode.decode((state / "legion" / f"{H1}.fastresume").read_bytes())
    assert (state / "legion" / f"{H1}.torrent").read_bytes() == b"d4:infod4:name4:Gameee"
    assert own[b"qBt-savePath"] == str(place).encode() and b"pieces" not in own and started
    assert any(t.startswith("qBittorrent: ") for t in texts) and "Moving into place..." in texts
    assert ("torrents/setDownloadPath", {"id": H1, "path": ""}) in client.calls  # Done: no hidden folder any more


def test_a_cancelled_download_removes_a_ported_torrent_and_what_it_downloaded(tmp_path, monkeypatch):
    state = tmp_path / "qBittorrent"
    (state / "desktop").mkdir(parents=True)
    (state / "desktop" / f"{H1}.torrent").write_bytes(b"de")
    (state / "desktop" / f"{H1}.fastresume").write_bytes(bencode.encode(_resume(["Game/game.exe"], "/x")))
    monkeypatch.setattr(paths, "QBITTORRENT_STATE", state)
    monkeypatch.setattr(storage, "this_host", lambda: "legion")
    place = tmp_path / "19851120 Windows"
    client = FakeClient({H1: place})
    monkeypatch.setattr(qbittorrent, "connect", lambda: None)
    monkeypatch.setattr(qbittorrent, "start", lambda p, c: client)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(storage.Cancelled):
        qbittorrent.download([H1], place, lambda f, t: None, cancel)
    assert ("torrents/delete", {"hashes": H1, "deleteFiles": "true"}) in client.calls
