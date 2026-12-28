import importlib.util
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from config.hosts import HOSTS
from test.fake_qbittorrent import FakeQBittorrent
from test.test_build_smoke import _built_host

_SCRIPT = Path(__file__).parents[1] / "config/app/qBittorrent/follow_moves.py"
_spec = importlib.util.spec_from_file_location("follow_moves", _SCRIPT)
follow_moves = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(follow_moves)

HDD = "/mnt/hdd/play#digital#content/19851120 Windows"
NVME = Path("/mnt/nvme")


def _torrent(h, save, content, state="stoppedUP"):
    return {"hash": h, "name": h, "save_path": save, "content_path": content, "state": state}


class FakeClient:
    def __init__(self, torrents, files=None):
        self._torrents = torrents
        self._files = files or {}  # hash -> file paths relative to its save path
        self.calls = []

    def torrents(self):
        return self._torrents

    def call(self, path, **fields):
        if path == "torrents/files":
            return json.dumps([{"name": n} for n in self._files[fields["hash"]]])
        self.calls.append((path, fields))
        for t in self._torrents:
            if path == "torrents/setLocation" and t["hash"] == fields["hashes"]:
                t["save_path"] = fields["location"]
        return ""


@patch.object(follow_moves, "CHECK_START", 0)
class FollowMovesTests(unittest.TestCase):
    def test_new_save_path(self) -> None:
        game = _torrent("g", HDD, f"{HDD}/Hades II")
        self.assertEqual(follow_moves.new_save_path(game, Path(f"{HDD}/Hades II"), NVME / "Hades II"), NVME)
        # A single-file torrent in a folder: its content path is the file
        quest = _torrent("q", "/hdd/Quest", "/hdd/Quest/4XVR/app.apk")
        self.assertEqual(follow_moves.new_save_path(quest, Path("/hdd/Quest/4XVR"), Path("/home/x/Quest/4XVR")),
                         Path("/home/x/Quest"))
        # A torrent inside the game's folder (an add-on of its own)
        addon = _torrent("a", f"{HDD}/Game", f"{HDD}/Game/Addon")
        self.assertEqual(follow_moves.new_save_path(addon, Path(f"{HDD}/Game"), NVME / "Game"), NVME / "Game")
        self.assertIsNone(follow_moves.new_save_path(game, Path(f"{HDD}/Other"), NVME / "Other"))

    def test_follow_points_the_torrent_and_rechecks(self) -> None:
        fake = FakeClient([_torrent("g", HDD, f"{HDD}/Hades II"), _torrent("o", HDD, f"{HDD}/Other")])
        partial = follow_moves.follow(fake, Path(f"{HDD}/Hades II"), NVME / "Hades II")
        self.assertEqual(fake.calls, [("torrents/stop", {"hashes": "g"}),
                                      ("torrents/setLocation", {"hashes": "g", "location": str(NVME)}),
                                      ("torrents/recheck", {"hashes": "g"})])  # It was stopped: it stays so
        self.assertEqual(partial, [])

    def test_follow_starts_again_a_torrent_that_was_running(self) -> None:
        fake = FakeClient([_torrent("g", HDD, f"{HDD}/Hades II", state="stalledUP")])
        follow_moves.follow(fake, Path(f"{HDD}/Hades II"), NVME / "Hades II")
        self.assertEqual([c[0] for c in fake.calls],
                         ["torrents/stop", "torrents/setLocation", "torrents/recheck", "torrents/start"])

    def test_follow_names_a_bigger_torrent_it_was_part_of(self) -> None:
        fake = FakeClient([_torrent("set", "/hdd", "/hdd/Collection")],
                          {"set": ["Collection/Game/a.exe", "Collection/Other/b.exe"]})
        self.assertEqual(follow_moves.follow(fake, Path("/hdd/Collection/Game"), NVME / "Game"), ["set"])
        self.assertEqual(fake.calls, [])

    def test_a_torrent_with_its_game_s_companions_follows_it(self) -> None:
        # Saved at the platform folder: the game's folder and its extras beside it
        both = _torrent("g", HDD, HDD)
        files = {"g": ["Elden Ring Nightreign/nightreign.exe", "zZzZz/Elden Ring Nightreign/_crack/x.dll"]}
        with TemporaryDirectory() as temporary:
            dest = Path(temporary) / "Elden Ring Nightreign"
            dest.mkdir()
            fake = FakeClient([both], files)
            self.assertEqual(follow_moves.follow(fake, Path(f"{HDD}/Elden Ring Nightreign"), dest), [])
            self.assertIn(("torrents/setLocation", {"hashes": "g", "location": temporary}), fake.calls)

    def test_a_switch_torrent_with_its_update_follows_its_game(self) -> None:
        switch = "/sd/20170303 Nintendo Switch"
        both = _torrent("s", switch, switch)
        files = {"s": ["Pikmin 4.nsp", "Pikmin 4.update.nsp", "zZzZz/Pikmin 4/dlc.nsp"]}
        fake = FakeClient([both], files)
        follow_moves.follow(fake, Path(f"{switch}/Pikmin 4.nsp"), Path("/hdd/20170303 Nintendo Switch/Pikmin 4.nsp"))
        self.assertIn(("torrents/setLocation", {"hashes": "s", "location": "/hdd/20170303 Nintendo Switch"}), fake.calls)

    def test_a_torrent_with_another_game_too_stays(self) -> None:
        both = _torrent("t", HDD, HDD)
        fake = FakeClient([both], {"t": ["Game/a.exe", "Other Game/b.exe"]})
        self.assertEqual(follow_moves.follow(fake, Path(f"{HDD}/Game"), NVME / "Game"), ["t"])
        self.assertEqual(fake.calls, [])

    def test_notes_are_applied_oldest_first_then_deleted(self) -> None:
        with TemporaryDirectory() as temporary:
            moves = Path(temporary)
            (moves / "2-b.json").write_text(json.dumps({"src": "/b/Game", "dest": "/c/Game"}))
            (moves / "1-a.json").write_text(json.dumps({"src": "/a/Game", "dest": "/b/Game"}))
            (moves / "3-bad.json").write_text("not json")
            applied = []
            with (
                patch.object(follow_moves, "MOVES", moves),
                patch.object(follow_moves, "connect", return_value=object()),
                patch.object(follow_moves, "follow", side_effect=lambda c, s, d: applied.append((str(s), str(d))) or []),
            ):
                follow_moves.main()
            self.assertEqual(applied, [("/a/Game", "/b/Game"), ("/b/Game", "/c/Game")])
            self.assertEqual([p.name for p in moves.iterdir()], ["3-bad.bad"])

    def test_notes_wait_while_qbittorrent_is_closed(self) -> None:
        with TemporaryDirectory() as temporary:
            moves = Path(temporary)
            note = moves / "1-a.json"
            note.write_text(json.dumps({"src": "/a", "dest": "/b"}))
            with patch.object(follow_moves, "MOVES", moves), patch.object(follow_moves, "PASSWORD_FILE", moves / "none"):
                follow_moves.main()
            self.assertTrue(note.exists())

    def test_a_login_qbittorrent_forgot_is_made_again(self) -> None:
        with FakeQBittorrent() as web, patch.object(follow_moves, "WEBUI", web.url):
            web.answers["torrents/info"] = "[]"
            client = follow_moves.Client(web.password)
            web.forget_all()
            self.assertEqual(client.torrents(), [])
            self.assertEqual(web.logins, 2)

    def test_installed_on_every_host(self) -> None:
        for host in HOSTS:
            with self.subTest(host=host), _built_host(host) as (build, _config):
                self.assertTrue(build.path("/usr/local/bin/x86-64-setup-qbittorrent-moves").is_file())
                self.assertTrue(build.path(
                    "/etc/systemd/user/default.target.wants/x86-64-setup-qbittorrent-moves.path").is_symlink())


if __name__ == "__main__":
    unittest.main()
