"""qBittorrent's speeds follow the disks (config/app/qBittorrent/transfer_speed.py)."""

import importlib
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test.fake_qbittorrent import FakeQBittorrent
from util.testing import fake_build

_SCRIPT = Path(__file__).resolve().parents[1] / "config/app/qBittorrent/transfer_speed.py"
_spec = importlib.util.spec_from_file_location("transfer_speed", _SCRIPT)
speed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(speed)
services = importlib.import_module("build.nb_setup_app_services")


class FakeClient:
    def __init__(self, password):
        self.password, self.set = password, []

    def set_limits(self, limits):
        self.set.append(limits)


class SpeedTests(unittest.TestCase):
    def test_playing_is_something_not_paused(self) -> None:
        self.assertFalse(speed.playing([{"DeviceName": "TV"}]))
        self.assertFalse(speed.playing([{"NowPlayingItem": {"Name": "Toy Story"}, "PlayState": {"IsPaused": True}}]))
        self.assertTrue(speed.playing([{}, {"NowPlayingItem": {"Name": "Toy Story"}, "PlayState": {"IsPaused": False}}]))

    def test_nothing_moves_while_the_upkeep_works_or_jellyfin_plays(self) -> None:
        for upkeep, film, limits in ((False, False, speed.USUAL), (True, False, speed.QUIET),
                                     (False, True, speed.QUIET)):
            with mock.patch.object(speed, "upkeep_running", lambda: upkeep), \
                    mock.patch.object(speed, "jellyfin_playing", lambda: film):
                self.assertEqual(speed.wanted(), limits)
        self.assertEqual(speed.QUIET, {"up_limit": 1024, "dl_limit": 1024})  # Not 0: qBittorrent's 0 is no limit

    def test_the_limits_are_set_only_when_they_change_or_for_a_new_run_of_qbittorrent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            password = Path(tmp) / "password"
            clients = []

            def connect(p):
                clients.append(FakeClient(p))
                return clients[-1]
            with mock.patch.object(speed, "QBITTORRENT_PASSWORD", password):
                follower = speed.Follower(connect)
                follower.step(speed.USUAL)  # Not running: nothing
                self.assertEqual(clients, [])
                password.write_text("one")
                follower.step(speed.USUAL)
                follower.step(speed.USUAL)  # Unchanged: left alone (a change by hand stays)
                follower.step(speed.QUIET)
                self.assertEqual(clients[0].set, [speed.USUAL, speed.QUIET])
                password.write_text("two")  # qBittorrent started again: a new login, set again
                follower.step(speed.QUIET)
                self.assertEqual(len(clients), 2)
                self.assertEqual(clients[1].set, [speed.QUIET])

    def test_the_upkeep_counts_while_its_oneshot_service_is_activating(self) -> None:
        for state, running in (("activating", True), ("active", True), ("inactive", False), ("failed", False)):
            answer = mock.Mock(stdout=f"{state}\n", returncode=0 if state == "active" else 3)
            with self.subTest(state=state), mock.patch.object(speed.subprocess, "run", return_value=answer):
                self.assertEqual(speed.upkeep_running(), running)

    def test_a_login_qbittorrent_forgot_is_made_again(self) -> None:
        with FakeQBittorrent() as web, mock.patch.object(speed, "QBITTORRENT", web.url):
            client = speed.QBittorrent(web.password)
            web.forget_all()
            client.set_limits(speed.QUIET)
            self.assertEqual((web.logins, web.requests), (2, ["app/setPreferences"]))

    def test_no_jellyfin_here_is_not_playing(self) -> None:
        with mock.patch.object(speed, "JELLYFIN_KEY", Path("/nonexistent/api_key")):
            self.assertFalse(speed.jellyfin_playing())

    def test_installed_and_started_with_the_session(self) -> None:
        with fake_build() as build:
            services.setup_qbittorrent_speed()
            self.assertTrue(build.path("/usr/local/bin/x86-64-setup-qbittorrent-speed").stat().st_mode & 0o111)
            unit = build.read("/etc/systemd/user/x86-64-setup-qbittorrent-speed.service")
            self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-qbittorrent-speed", unit)
            self.assertTrue(
                build.path("/etc/systemd/user/default.target.wants/x86-64-setup-qbittorrent-speed.service").is_symlink()
            )


if __name__ == "__main__":
    unittest.main()
