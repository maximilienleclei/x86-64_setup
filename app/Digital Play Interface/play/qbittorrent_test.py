from pathlib import Path

from play import qbittorrent


def _torrent(h, save, content, state="stoppedUP"):
    return {"hash": h, "name": h, "save_path": save, "content_path": content, "state": state}


class FakeClient:
    def __init__(self, torrents):
        self._torrents = torrents
        self.calls = []

    def torrents(self):
        return self._torrents

    def call(self, path, **fields):
        self.calls.append((path, fields))
        return ""


HDD = "/mnt/hdd/play#digital#content/19851120 Windows"
NVME = Path("/mnt/nvme")


def test_new_save_path():
    game = _torrent("g", HDD, f"{HDD}/Hades II")
    assert qbittorrent.new_save_path(game, Path(f"{HDD}/Hades II"), NVME / "Hades II") == NVME
    rom = _torrent("r", "/sd/20000304 PlayStation 2", "/sd/20000304 PlayStation 2/Killer7.iso")
    assert qbittorrent.new_save_path(rom, Path(rom["content_path"]), Path("/home/x/20000304 PlayStation 2/Killer7.iso")) \
        == Path("/home/x/20000304 PlayStation 2")
    # A torrent whose top folder is inside the game's folder (an add-on in its own torrent)
    addon = _torrent("a", f"{HDD}/Game", f"{HDD}/Game/Addon")
    assert qbittorrent.new_save_path(addon, Path(f"{HDD}/Game"), NVME / "Game") == NVME / "Game"
    assert qbittorrent.new_save_path(game, Path(f"{HDD}/Other"), NVME / "Other") is None


def test_follow_move_points_the_torrent_and_rechecks():
    fake = FakeClient([_torrent("g", HDD, f"{HDD}/Hades II"), _torrent("o", HDD, f"{HDD}/Other")])
    note = qbittorrent.follow_move(Path(f"{HDD}/Hades II"), NVME / "Hades II", lambda: fake)
    assert fake.calls == [("torrents/setLocation", {"hashes": "g", "location": str(NVME)}),
                          ("torrents/recheck", {"hashes": "g"})]
    assert note == "qBittorrent follows it"


def test_follow_move_says_when_a_bigger_torrent_loses_files():
    fake = FakeClient([_torrent("set", "/mnt/hdd", "/mnt/hdd/Collection")])
    note = qbittorrent.follow_move(Path("/mnt/hdd/Collection/Game"), NVME / "Game", lambda: fake)
    assert fake.calls == [] and "misses its files" in note


def test_follow_move_without_qbittorrent():
    def unreachable():
        raise qbittorrent.Unreachable("qBittorrent isn't running")
    assert qbittorrent.follow_move(Path("/a/Game"), Path("/b/Game"), unreachable) is None
