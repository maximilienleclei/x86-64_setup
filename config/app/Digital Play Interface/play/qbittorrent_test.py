import io
import json
import urllib.error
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


def _torrent(names: list[str], length: int = 10) -> bytes:
    return bencode.encode({b"info": {b"name": b"Release", b"files": [
        {b"length": length, b"path": [p.encode() for p in n.split("/")]} for n in names]}})


def test_a_ported_fastresume_downloads_into_the_hidden_folder_and_never_an_extra(tmp_path):
    resume = _resume(["Game/game.exe", "zZzZz/Game/extra.exe"], "/desktop/path")
    resume[b"file_priority"] = [0, 0]  # Its files deleted on the desktop: none wanted there
    files = qbittorrent.names(_torrent(["Release/game.exe", "Release/extra.exe"]), resume)
    save = tmp_path / "19851120 Windows"
    hidden = qbittorrent.hidden_folder(save, H1)
    d = qbittorrent.ported(resume, files, save, hidden)
    assert b"pieces" not in d and b"piece_priority" not in d  # It checks and downloads: nothing of the desktop's
    assert d[b"qBt-savePath"] == str(save).encode() and d[b"qBt-downloadPath"] == d[b"save_path"] == str(hidden).encode()
    assert hidden.parent == save and hidden.name.startswith(".")  # Hidden: never shows as a game
    assert d[b"file_priority"] == [1, 0] and (d[b"paused"], d[b"auto_managed"]) == (0, 1)
    assert d[b"total_uploaded"] == 0 and qbittorrent.ported(resume, files, save, hidden, keep_stats=True)[b"total_uploaded"] == 99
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
    (state / "desktop" / f"{H1}.torrent").write_bytes(_torrent(["Game/game.exe"]))
    (state / "desktop" / f"{H1}.fastresume").write_bytes(bencode.encode(_resume(["Game/game.exe"], "/x")))
    monkeypatch.setattr(paths, "QBITTORRENT_STATE", state)
    monkeypatch.setattr(storage, "this_host", lambda: "legion")
    monkeypatch.setattr(qbittorrent, "POLL_S", 0)
    place = tmp_path / "content" / "19851120 Windows"
    client = FakeClient({H1: place})
    started = []
    monkeypatch.setattr(qbittorrent, "connect", lambda: None)  # Not running: nothing to close
    monkeypatch.setattr(qbittorrent, "start", lambda p, c: started.append(True) or client)
    closed = []
    monkeypatch.setattr(qbittorrent, "shutdown", lambda c, p, cancel: closed.append(c))
    texts = []
    qbittorrent.download([H1], place, lambda f, t: texts.append(t), threading.Event())
    own = bencode.decode((state / "legion" / f"{H1}.fastresume").read_bytes())
    assert (state / "legion" / f"{H1}.torrent").read_bytes() == _torrent(["Game/game.exe"])
    assert own[b"qBt-savePath"] == str(place).encode() and b"pieces" not in own and started
    assert any(t.startswith("qBittorrent: ") for t in texts) and "Moving into place..." in texts
    assert ("torrents/setDownloadPath", {"id": H1, "path": ""}) in client.calls  # Done: no hidden folder any more
    assert client.calls[-1] == ("torrents/delete", {"hashes": H1, "deleteFiles": "false"})  # Not the desktop: removed, files kept
    assert closed == [client]  # Started for this download: closed again


def test_a_cancelled_download_removes_a_ported_torrent_and_what_it_downloaded(tmp_path, monkeypatch):
    state = tmp_path / "qBittorrent"
    (state / "desktop").mkdir(parents=True)
    (state / "desktop" / f"{H1}.torrent").write_bytes(_torrent(["Game/game.exe"]))
    (state / "desktop" / f"{H1}.fastresume").write_bytes(bencode.encode(_resume(["Game/game.exe"], "/x")))
    monkeypatch.setattr(paths, "QBITTORRENT_STATE", state)
    monkeypatch.setattr(storage, "this_host", lambda: "legion")
    place = tmp_path / "19851120 Windows"
    client = FakeClient({H1: place})
    monkeypatch.setattr(qbittorrent, "connect", lambda: None)
    monkeypatch.setattr(qbittorrent, "start", lambda p, c: client)
    closed = []
    monkeypatch.setattr(qbittorrent, "shutdown", lambda c, p, cancel: closed.append(c))
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(storage.Cancelled):
        qbittorrent.download([H1], place, lambda f, t: None, cancel)
    assert ("torrents/delete", {"hashes": H1, "deleteFiles": "true"}) in client.calls
    assert closed == [client]  # Started for it: closed again, cancelled too


def test_closing_qbittorrent_is_a_post_and_a_refusal_is_an_error(monkeypatch):
    methods, answer = [], [io.BytesIO(b"")]

    class Opener:
        def open(self, request, timeout):
            methods.append((request.full_url.rsplit("/api/v2/", 1)[1], request.get_method()))
            if isinstance(answer[0], Exception):
                raise answer[0]
            return answer[0]

    client = qbittorrent.Client.__new__(qbittorrent.Client)  # Not logged in: no qBittorrent here
    client.opener = Opener()
    monkeypatch.setattr(qbittorrent, "_running", lambda: False)
    qbittorrent.shutdown(client, lambda f, t: None, threading.Event())
    assert methods == [("app/shutdown", "POST")]
    answer[0] = urllib.error.HTTPError("", 405, "Method Not Allowed", None, None)
    with pytest.raises(storage.JobError, match="refused to close"):
        qbittorrent.shutdown(client, lambda f, t: None, threading.Event())


def test_a_torrent_that_receives_nothing_is_announced_again_less_and_less_often():
    client = FakeClient({})
    reannounce = qbittorrent._Reannounce(client)
    torrent = {"name": "Game", "state": "stalledDL", "progress": 0.0, "downloaded_session": 0}
    announced = []
    for now in range(0, 200, 2):
        before = len(client.calls)
        reannounce.look({H1: torrent}, now)
        announced += [now] * (len(client.calls) - before)
    assert announced == [20, 60, 140]
    assert set(map(str, client.calls)) == {str(("torrents/reannounce", {"hashes": H1}))}
    reannounce.look({H1: torrent | {"state": "downloading", "downloaded_session": 5}}, 1000)  # Data: no more
    reannounce.look({H2: torrent | {"state": "queuedDL"}}, 1000)  # Not its turn yet: not announced
    reannounce.look({H2: torrent | {"state": "queuedDL"}}, 2000)
    assert len(client.calls) == 3


def test_a_torrents_size_is_every_file_but_the_extras_and_is_found_from_a_machine_that_has_it(tmp_path, monkeypatch):
    resume = _resume(["Game/game.exe", "zZzZz/Game/extra.exe"], "/x")
    resume[b"file_priority"] = [0, 0]
    torrent = _torrent(["Release/game.exe", "Release/extra.exe"], length=7)
    assert qbittorrent.wanted_size(torrent, bencode.encode(resume)) == 7
    state = tmp_path / "qBittorrent"
    (state / "desktop").mkdir(parents=True)
    (state / "desktop" / f"{H1}.torrent").write_bytes(torrent)
    (state / "desktop" / f"{H1}.fastresume").write_bytes(bencode.encode(resume))
    monkeypatch.setattr(paths, "QBITTORRENT_STATE", state)
    monkeypatch.setattr(qbittorrent, "_machines", lambda: ["desktop"])
    assert qbittorrent.fetch_sizes([H1]) == {H1: 7}
    assert qbittorrent.size([H1]) == 7 and qbittorrent.size([H1, H2]) is None  # One not known yet: no size


def _own_torrent(state: Path, host: str, h: str, save: Path, files: list[str]):
    own = state / host
    own.mkdir(parents=True, exist_ok=True)
    (own / f"{h}.torrent").write_bytes(_torrent([f"Release/{f}" for f in files]))
    resume = _resume(files, str(save))
    (own / f"{h}.fastresume").write_bytes(bencode.encode(resume))
    return own


@pytest.mark.parametrize("host", ["desktop", "legion"])
def test_deleting_a_torrent_games_last_copy_empties_its_torrent_on_the_desktop_and_removes_it_elsewhere(
        tmp_path, monkeypatch, host):
    state = tmp_path / "qBittorrent"
    windows = tmp_path / "19851120 Windows"
    monkeypatch.setattr(paths, "QBITTORRENT_STATE", state)
    monkeypatch.setattr(storage, "this_host", lambda: host)
    monkeypatch.setattr(qbittorrent, "connect", lambda: None)  # Closed: its BT_backup
    own = _own_torrent(state, host, H1, windows, ["Game/game.exe", "zZzZz/Game/x"])
    _own_torrent(state, host, H2, tmp_path, [f"{ARCADE}/dkong.zip", f"{ARCADE}/galaxian.zip"])  # A pack
    qbittorrent.forget(windows / "Game")
    qbittorrent.forget(tmp_path / ARCADE / "dkong.zip")
    pack = bencode.decode((own / f"{H2}.fastresume").read_bytes())
    assert pack[b"file_priority"] == [0, 1]  # Its other games still wanted
    if host == "desktop":  # Kept, emptied, stopped
        kept = bencode.decode((own / f"{H1}.fastresume").read_bytes())
        assert kept[b"file_priority"] == [0, 0] and kept[b"paused"] == 1 and b"pieces" not in kept
    else:
        assert not (own / f"{H1}.fastresume").exists() and not (own / f"{H1}.torrent").exists()


def test_deleting_through_a_running_qbittorrent(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "this_host", lambda: "legion")
    windows = tmp_path / "19851120 Windows"

    class Live(FakeClient):
        def json(self, route, **fields):
            if route == "torrents/info":
                return [{"hash": H1, "name": "Game", "save_path": str(windows)}]
            return [{"index": 0, "name": "Game/game.exe", "priority": 1}, {"index": 1, "name": "zZzZz/Game/x", "priority": 0}]
    client = Live({})
    monkeypatch.setattr(qbittorrent, "connect", lambda: client)
    qbittorrent.forget(windows / "Game")
    assert client.calls == [("torrents/filePrio", {"hash": H1, "id": "0", "priority": "0"}),
                            ("torrents/delete", {"hashes": H1, "deleteFiles": "false"})]


def test_the_desktop_keeps_a_downloaded_torrent_to_seed_it(tmp_path, monkeypatch):
    state = tmp_path / "qBittorrent"
    _own_torrent(state, "desktop", H1, tmp_path / "x", ["Game/game.exe"])
    monkeypatch.setattr(paths, "QBITTORRENT_STATE", state)
    monkeypatch.setattr(storage, "this_host", lambda: "desktop")
    monkeypatch.setattr(qbittorrent, "POLL_S", 0)
    place = tmp_path / "19851120 Windows"
    client = FakeClient({H1: place})
    monkeypatch.setattr(qbittorrent, "connect", lambda: None)
    monkeypatch.setattr(qbittorrent, "start", lambda p, c: client)
    qbittorrent.download([H1], place, lambda f, t: None, threading.Event())
    assert not any(route == "torrents/delete" for route, _ in client.calls)


def test_a_qbittorrent_that_was_already_running_stays_open(tmp_path, monkeypatch):
    state = tmp_path / "qBittorrent"
    _own_torrent(state, "legion", H1, tmp_path / "x", ["Game/game.exe"])
    monkeypatch.setattr(paths, "QBITTORRENT_STATE", state)
    monkeypatch.setattr(storage, "this_host", lambda: "legion")
    monkeypatch.setattr(qbittorrent, "POLL_S", 0)
    place = tmp_path / "19851120 Windows"
    client = FakeClient({H1: place})
    monkeypatch.setattr(qbittorrent, "connect", lambda: client)  # Open already (closed to add the torrent, started again)
    monkeypatch.setattr(qbittorrent, "start", lambda p, c: client)
    closed = []
    monkeypatch.setattr(qbittorrent, "shutdown", lambda c, p, cancel: closed.append(c))
    qbittorrent.download([H1], place, lambda f, t: None, threading.Event())
    assert closed == [client]  # Only the close that let the torrent in: not closed again at the end


def _web_interface(monkeypatch, status: int, body: bytes, cookie: str | None):
    """A local server answering a login as qBittorrent does."""
    import http.server

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(status)
            if cookie:
                self.send_header("Set-Cookie", f"{cookie}=abc; HttpOnly; path=/")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(qbittorrent, "WEBUI", f"http://127.0.0.1:{server.server_port}")
    return server


@pytest.mark.parametrize("status, body, cookie", [(204, b"", "QBT_SID_8085"), (200, b"Ok.", "SID")])
def test_a_login_is_accepted_as_qbittorrent_5_3_and_older_answer_it(monkeypatch, status, body, cookie):
    server = _web_interface(monkeypatch, status, body, cookie)
    try:
        qbittorrent.Client("password")
    finally:
        server.shutdown()


def test_a_refused_login_is_one(monkeypatch):
    server = _web_interface(monkeypatch, 200, b"Fails.", None)
    try:
        with pytest.raises(storage.JobError):
            qbittorrent.Client("wrong")
    finally:
        server.shutdown()


def test_a_torrent_only_the_desktop_has_is_found_over_ssh_where_its_folder_isnt_synced(tmp_path, monkeypatch):
    # A machine that doesn't sync the desktop's folder has it neither here nor in Proton Drive's index
    import subprocess

    from play import devices
    from save import proton_drive
    monkeypatch.setattr(paths, "CLOUD_ROOT", tmp_path)
    monkeypatch.setattr(paths, "QBITTORRENT_STATE", tmp_path / "consume/app/qBittorrent")
    monkeypatch.setattr(storage, "this_host", lambda: "deck")
    monkeypatch.setattr(proton_drive, "children", lambda folder: [])
    asked = []

    def run(cmd, **kw):
        asked.append(cmd)
        return subprocess.CompletedProcess(cmd, 0 if cmd[-1].endswith("aa.fastresume") else 1)
    monkeypatch.setattr(subprocess, "run", run)
    assert qbittorrent._holder("aa") == "desktop"
    assert "desktop" in asked[0] and asked[0][-3:] == ["test", "-f", str(devices.REMOTE_HOME / "consume/app/qBittorrent/desktop/aa.fastresume")]
    assert qbittorrent._holder("bb") is None


def test_a_paused_download_stops_its_torrents_until_resumed(tmp_path, monkeypatch):
    monkeypatch.setattr(qbittorrent, "POLL_S", 0)
    place = tmp_path / "19851120 Windows"
    client = FakeClient({H1: place})
    cancel = storage.Control()
    cancel.pause()
    texts = []
    thread = threading.Thread(target=qbittorrent._follow, args=(client, [H1], {H1: place},
                                                                 lambda f, t: texts.append(t), cancel), daemon=True)
    thread.start()
    thread.join(0.3)
    assert thread.is_alive() and client.calls == [("torrents/stop", {"hashes": H1})] and client.looks == 0
    assert texts == ["Paused while a game runs"]
    cancel.resume()
    thread.join(5)
    assert not thread.is_alive() and client.calls == [("torrents/stop", {"hashes": H1}), ("torrents/start", {"hashes": H1})]
