import shutil
import threading
from pathlib import Path

import pytest

from play import dropbox_sync, storage
from play.storage import Cancelled, JobError, Location
from save import dropbox


class FakeDropbox:
    """The daemon, over a fake cloud (path -> bytes, folders implied): what isn't excluded
    is on disk. Like the real one, it refuses ("unrecognized") what's inside a folder it
    doesn't sync, and in one just included, for its first `recognize_after` tries."""

    def __init__(self, root: Path, cloud: dict[str, bytes], excluded, recognize_after=2):
        self.root, self.cloud, self.excluded = root, cloud, {str(root / p) for p in excluded}
        self.recognize_after = recognize_after
        self._fresh: dict[str, int] = {}  # Just included folder -> tries before its content is known
        self.sync()

    def _known(self, path: str) -> bool:
        p = Path(path)
        return (not any(p.is_relative_to(e) and p != Path(e) for e in self.excluded)
                and not any(p.is_relative_to(f) and p != Path(f) and n > 0 for f, n in self._fresh.items()))

    def _is_excluded(self, path: Path) -> bool:
        return any(path == Path(e) or path.is_relative_to(e) for e in self.excluded)

    def sync(self):
        for rel, data in self.cloud.items():
            path = self.root / rel
            if self._is_excluded(path):
                if path.exists():
                    path.unlink()
            elif not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        for e in self.excluded:
            if Path(e).is_dir():
                shutil.rmtree(e)

    def list_folder(self, folder: Path) -> list[str]:
        return sorted({Path(rel).relative_to(folder.relative_to(self.root)).parts[0] for rel in self.cloud
                       if Path(rel).is_relative_to(folder.relative_to(self.root))})

    def __call__(self, name, args=None, timeout=5):
        if name == "get_ignore_set":
            return {"ignore_set": sorted(self.excluded)}
        if name == "icon_overlay_file_status":
            return {"status": ["up to date"]}
        paths = args["paths"]
        if name == "ignore_set_remove":
            removed = [p for p in paths if p in self.excluded]
            self.excluded -= set(removed)
            self._fresh.update({p: self.recognize_after for p in removed})
            self.sync()
            return {"removed": removed, "unrecognized": [p for p in paths if p not in removed]}
        if name == "ignore_set_add":
            known = [p for p in paths if self._known(p)]
            self._fresh = {f: n - 1 for f, n in self._fresh.items()}
            self.excluded |= set(known)
            self.sync()
            return {"ignored": known, "unrecognized": [p for p in paths if p not in known]}
        raise AssertionError(name)


@pytest.fixture
def cloud(tmp_path, monkeypatch):
    root = tmp_path / "Dropbox"
    content = root / "content"
    monkeypatch.setattr(dropbox_sync.paths, "DROPBOX_ROOT", root)
    monkeypatch.setattr(dropbox_sync.paths, "DROPBOX_CONTENT", content)
    monkeypatch.setattr(dropbox_sync, "POLL_S", 0.01)

    def make(files, excluded, **kwargs):
        fake = FakeDropbox(root, files, excluded, **kwargs)
        monkeypatch.setattr(dropbox, "command", fake)

        def api(endpoint, body=None):
            assert endpoint == "files/list_folder"
            return {"entries": [{"name": n} for n in fake.list_folder(root / body["path"].lstrip("/"))],
                    "has_more": False}
        monkeypatch.setattr(storage, "dropbox_api", api)
        return fake, content
    return make


NES = "content/19830715 Family Computer"
WIN = "content/19851120 Windows"


def test_excluded_games(cloud):
    fake, content = cloud({f"{WIN}/RimWorld/game.exe": b"x", f"{WIN}/Celeste/game.exe": b"x",
                           f"{NES}/Super Mario Bros.nes": b"x", f"{NES}/Dr. Mario.nes": b"x",
                           "other/thing.txt": b"x"},
                          [f"{WIN}/RimWorld", NES, "other"])
    entries, stale = dropbox_sync.excluded_entries()
    # One by one: right away; inside a platform folder excluded as a whole: once listed
    assert entries == [("19851120 Windows", "RimWorld", str(content / "19851120 Windows/RimWorld"))]
    assert stale == [content / "19830715 Family Computer"]
    dropbox_sync.listings(stale)
    entries, stale = dropbox_sync.excluded_entries()
    nes = content / "19830715 Family Computer"
    assert entries == [("19830715 Family Computer", "Dr. Mario", str(nes / "Dr. Mario.nes")),
                       ("19830715 Family Computer", "Super Mario Bros", str(nes / "Super Mario Bros.nes")),
                       ("19851120 Windows", "RimWorld", str(content / "19851120 Windows/RimWorld"))]
    assert stale == []


def test_game_names():
    assert dropbox_sync._game_name("Super Mario Bros. 3.nes") == "Super Mario Bros. 3"
    assert dropbox_sync._game_name("Pokemon X.3ds") == "Pokemon X"
    for name in ("Dr. Mario", "Version 1.2", "S.T.A.L.K.E.R.", "RimWorld"):
        assert dropbox_sync._game_name(name) == name


def test_dropbox_not_running():
    assert dropbox_sync.excluded_entries() == (None, [])  # (conftest: no daemon in tests)


def test_download_and_unsync_a_game_excluded_by_itself(cloud):
    fake, content = cloud({f"{WIN}/RimWorld/game.exe": b"x" * 10, f"{WIN}/Celeste/game.exe": b"x"},
                          [f"{WIN}/RimWorld"])
    game = content / "19851120 Windows/RimWorld"
    texts = []
    dropbox_sync.download(game, lambda f, t: texts.append(t), threading.Event())
    assert (game / "game.exe").exists() and str(game) not in fake.excluded
    assert "Downloading from Dropbox: 10 B" in texts
    dropbox_sync.unsync(game, lambda f, t: None, threading.Event())
    assert not game.exists() and str(game) in fake.excluded
    assert (content / "19851120 Windows/Celeste").exists()  # Others stay


def test_download_one_game_of_an_excluded_platform(cloud):
    fake, content = cloud({f"{NES}/Super Mario Bros.nes": b"x", f"{NES}/Dr. Mario.nes": b"x",
                           f"{NES}/Tetris.nes": b"x"}, [NES])
    nes = content / "19830715 Family Computer"
    dropbox_sync.download(nes / "Tetris.nes", lambda f, t: None, threading.Event())
    assert sorted(p.name for p in nes.iterdir()) == ["Tetris.nes"]  # Only it
    assert {str(nes / "Dr. Mario.nes"), str(nes / "Super Mario Bros.nes")} <= fake.excluded
    # Its last game here gone: the whole platform folder is excluded again
    dropbox_sync.unsync(nes / "Tetris.nes", lambda f, t: None, threading.Event())
    assert str(nes) in fake.excluded and not nes.exists()


def test_dropbox_never_takes_the_others_out(cloud, monkeypatch):
    fake, content = cloud({f"{NES}/Tetris.nes": b"x", f"{NES}/Dr. Mario.nes": b"x"}, [NES], recognize_after=10**6)
    monkeypatch.setattr(dropbox_sync, "RECOGNIZE_TIMEOUT_S", 0.3)
    with pytest.raises(JobError, match="didn't take 1 other games"):
        dropbox_sync.download(content / "19830715 Family Computer/Tetris.nes", lambda f, t: None, threading.Event())


def test_cancelled_download_is_excluded_again(cloud):
    fake, content = cloud({f"{WIN}/RimWorld/game.exe": b"x"}, [f"{WIN}/RimWorld"])
    game = content / "19851120 Windows/RimWorld"
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(Cancelled):
        dropbox_sync.download(game, lambda f, t: None, cancel)
    assert not game.exists() and str(game) in fake.excluded


def test_size_in_dropbox(cloud, monkeypatch):
    fake, content = cloud({}, [])
    answers = {
        ("files/get_metadata", "/content/a.gba"): {".tag": "file", "size": 32},
        ("files/get_metadata", "/content/Game"): {".tag": "folder"},
        ("files/list_folder", "/content/Game"): {"entries": [{".tag": "file", "size": 10}, {".tag": "folder"}],
                                                 "has_more": True, "cursor": "c"},
        ("files/list_folder/continue", None): {"entries": [{".tag": "file", "size": 5}], "has_more": False},
    }
    monkeypatch.setattr(storage, "dropbox_api", lambda endpoint, body=None: answers[(endpoint, body.get("path"))])
    assert dropbox_sync.fetch_size(content / "a.gba") == 32
    assert dropbox_sync.fetch_size(content / "Game") == 15
    assert dropbox_sync.cloud_size(content / "Game") == 15
    assert dropbox_sync.cloud_size(content / "Other") is None
    assert dropbox_sync.size_is_fresh(content / "Game")
    # Kept across restarts
    monkeypatch.setattr(dropbox_sync, "SIZES", storage.SizeCache(dropbox_sync.SIZES.file))
    assert dropbox_sync.cloud_size(content / "Game") == 15 and dropbox_sync.size_is_fresh(content / "Game")


def test_cloud_only_titles():
    dropbox_sync.set_cloud_only({"rimworld": [("19851120 Windows", "/x/RimWorld")]})
    assert dropbox_sync.cloud_path("rimworld") == Path("/x/RimWorld")
    assert dropbox_sync.cloud_path("other") is None


@pytest.fixture
def web(tmp_path, monkeypatch):
    """The web API over a fake cloud: {Dropbox path: bytes}; downloads append (resume) as the real one."""
    root = tmp_path / "Dropbox"
    monkeypatch.setattr(dropbox_sync.paths, "DROPBOX_ROOT", root)
    files: dict[str, bytes] = {}
    fetched = []

    def api(endpoint, body=None):
        path = body.get("path", "")
        if endpoint == "files/get_metadata":
            if path in files:
                return {".tag": "file", "size": len(files[path]), "path_display": path, "path_lower": path.lower()}
            return {".tag": "folder", "path_display": path, "path_lower": path.lower()}
        assert endpoint == "files/list_folder" and body["recursive"]
        return {"entries": [{".tag": "file", "size": len(d), "path_display": p, "path_lower": p.lower()}
                            for p, d in files.items() if p.startswith(path + "/")], "has_more": False}

    def download(cloud, dest, on_bytes, cancel):
        fetched.append(cloud)
        have = dest.stat().st_size if dest.exists() else 0
        with open(dest, "ab") as f:
            f.write(files[cloud][have:])
        on_bytes(len(files[cloud]) - have)
    monkeypatch.setattr(storage, "dropbox_api", api)
    monkeypatch.setattr(storage, "dropbox_download", download)
    drive = tmp_path / "sd" / "20010321 Game Boy Advance"
    return root, files, fetched, Location("SD_512GB", "sd", drive, drive.parent)


def test_download_a_rom_file_straight_to_a_drive(web):
    root, files, fetched, sd = web
    files["/content/20010321 Game Boy Advance/Mother 3.gba"] = b"m" * 100
    calls = []
    dest = dropbox_sync.download_to(root / "content/20010321 Game Boy Advance/Mother 3.gba", sd,
                                    lambda f, t: calls.append(f), threading.Event())
    assert dest == sd.path / "Mother 3.gba" and dest.read_bytes() == b"m" * 100
    assert 1.0 in calls and not storage.partial_path(dest).exists()


def test_download_a_folder_resumes(web):
    root, files, fetched, sd = web
    files["/content/x/Game/a.bin"] = b"a" * 10
    files["/content/x/Game/sub/b.bin"] = b"b" * 20
    partial = storage.partial_path(sd.path / "Game")
    (partial / "sub").mkdir(parents=True)
    (partial / "a.bin").write_bytes(b"a" * 10)      # Done before an interruption
    (partial / "sub" / "b.bin").write_bytes(b"b" * 5)  # Half done
    dest = dropbox_sync.download_to(root / "content/x/Game", sd, lambda f, t: None, threading.Event())
    assert fetched == ["/content/x/Game/sub/b.bin"]
    assert (dest / "a.bin").read_bytes() == b"a" * 10 and (dest / "sub" / "b.bin").read_bytes() == b"b" * 20


def test_cancelled_direct_download_is_removed(web, monkeypatch):
    root, files, fetched, sd = web
    files["/content/x/Game/a.bin"] = b"a"

    def cancelled(cloud, dest, on_bytes, cancel):
        dest.write_bytes(b"half")
        raise Cancelled()
    monkeypatch.setattr(storage, "dropbox_download", cancelled)
    with pytest.raises(Cancelled):
        dropbox_sync.download_to(root / "content/x/Game", sd, lambda f, t: None, threading.Event())
    assert not storage.partial_path(sd.path / "Game").exists() and not (sd.path / "Game").exists()


def test_direct_download_needs_room(web, monkeypatch):
    root, files, fetched, sd = web
    files["/content/x/Big.iso"] = b"i" * 100
    monkeypatch.setattr(dropbox_sync.shutil, "disk_usage", lambda p: type("U", (), {"free": 50})())
    with pytest.raises(JobError, match="Not enough space"):
        dropbox_sync.download_to(root / "content/x/Big.iso", sd, lambda f, t: None, threading.Event())


def test_listings_kept_for_the_next_start(cloud, monkeypatch):
    """What's in an excluded platform folder is known at once at the next start (listed again after a while)."""
    fake, content = cloud({f"{NES}/Tetris.nes": b"x"}, [NES])
    entries, stale = dropbox_sync.excluded_entries()
    dropbox_sync.listings(stale)
    monkeypatch.setattr(dropbox_sync, "_listings", None)  # A new start
    monkeypatch.setattr(storage, "dropbox_api", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    entries, stale = dropbox_sync.excluded_entries()
    assert [n for _, n, _ in entries] == ["Tetris"] and stale == []
    monkeypatch.setattr(dropbox_sync, "LISTING_TTL_S", -1)  # Old: still used, listed again
    entries, stale = dropbox_sync.excluded_entries()
    assert [n for _, n, _ in entries] == ["Tetris"] and stale == [content / "19830715 Family Computer"]
    dropbox_sync.listings(stale)  # Offline: the last listing stays
    assert [n for _, n, _ in dropbox_sync.excluded_entries()[0]] == ["Tetris"]
