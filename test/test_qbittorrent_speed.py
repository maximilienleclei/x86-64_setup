"""qBittorrent's speeds follow the disks (config/app/qBittorrent/transfer_speed.py)."""

import importlib
import importlib.util
import json
import tempfile
import time
import urllib.request
import unittest
from pathlib import Path
from unittest import mock

from gi.repository import GLib

from test.fake_qbittorrent import FakeQBittorrent
from util.testing import fake_build

_SCRIPT = Path(__file__).resolve().parents[1] / "config/app/qBittorrent/transfer_speed.py"
_spec = importlib.util.spec_from_file_location("transfer_speed", _SCRIPT)
speed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(speed)
services = importlib.import_module("build.nb_setup_app_services")
_mirror_spec = importlib.util.spec_from_file_location(
    "jellyfin_mirror", Path(__file__).resolve().parents[1] / "config/app/Jellyfin/jellyfin_mirror.py")
mirror = importlib.util.module_from_spec(_mirror_spec)
_mirror_spec.loader.exec_module(mirror)


class FakeFollower:
    def __init__(self):
        self.steps = []

    def step(self, limits):
        self.steps.append(limits)


class FakeBus:
    """A bus with one systemd unit: its signal handler kept, its ActiveState answered."""

    def __init__(self, state):
        self.state, self.calls, self.handlers = state, [], []

    def signal_subscribe(self, sender, interface, member, path, arg0, flags, handler):
        self.handlers.append((sender, interface, member, path, handler))

    def call_sync(self, name, path, interface, method, parameters, reply_type, flags, timeout):
        self.calls.append((path, method))
        return GLib.Variant("(v)", (GLib.Variant("s", self.state),)) if method == "Get" else None

    def change(self, path, **properties):
        variants = {k: GLib.Variant("s", v) for k, v in properties.items()}
        parameters = GLib.Variant("(sa{sv}as)", (speed.UNIT_INTERFACE, variants, []))
        for _sender, _interface, _member, watched, handler in self.handlers:
            if watched == path:
                handler(self, "x", path, "org.freedesktop.DBus.Properties", "PropertiesChanged", parameters)


def post(kind, device="tv", paused=False):
    return {"NotificationType": kind, "DeviceId": device, "IsPaused": paused, "Name": "Toy Story"}


class FakeClient:
    def __init__(self, password):
        self.password, self.set = password, []

    def set_limits(self, limits):
        self.set.append(limits)


class SpeedTests(unittest.TestCase):
    def test_playing_is_something_not_paused(self) -> None:
        self.assertEqual(speed.playing([{"DeviceName": "TV"}]), set())
        self.assertEqual(speed.playing([{"DeviceId": "tv", "NowPlayingItem": {"Name": "Toy Story"},
                                         "PlayState": {"IsPaused": True}}]), set())
        self.assertEqual(speed.playing([{}, {"DeviceId": "tv", "NowPlayingItem": {"Name": "Toy Story"},
                                             "PlayState": {"IsPaused": False}}]), {"tv"})

    def test_a_device_plays_from_its_start_or_progress_until_its_pause_or_stop(self) -> None:
        playback = speed.Playback()
        playback.post(post("PlaybackStart"), 100)
        self.assertEqual((playback.until, playback.deadline()), ({"tv": 100 + speed.STALE}, 100 + speed.STALE))
        playback.post(post("PlaybackProgress"), 110)  # Each post moves its deadline
        playback.post(post("ItemAdded", device="phone"), 110)  # Not a playback's
        self.assertEqual(playback.until, {"tv": 110 + speed.STALE})
        playback.post(post("PlaybackProgress", paused=True), 120)
        self.assertIsNone(playback.deadline())
        playback.post(post("PlaybackProgress"), 130)
        playback.post(post("PlaybackStart", device="phone"), 130)
        playback.post(post("PlaybackStop"), 140)
        self.assertEqual(set(playback.until), {"phone"})

    def test_nothing_moves_while_the_upkeep_works_or_jellyfin_plays(self) -> None:
        follower = FakeFollower()
        situation = speed.Speed(follower)
        situation.upkeep_state("inactive")
        situation.upkeep_state("activating")  # The upkeep started
        situation.upkeep_state("inactive")
        self.assertEqual(follower.steps, [speed.USUAL, speed.QUIET, speed.USUAL])
        situation.post(post("PlaybackStart"))
        self.assertEqual(follower.steps[-1], speed.QUIET)
        self.assertIsNotNone(situation.timer)  # Asked again at its deadline, unless a post comes first
        situation.post(post("PlaybackProgress", paused=True))
        self.assertEqual(follower.steps[-1], speed.USUAL)
        self.assertIsNone(situation.timer)  # Nothing plays: nothing to wait for
        situation.post(post("PlaybackProgress"))
        situation.jellyfin_state("deactivating")  # Jellyfin stopped: its sessions with it
        self.assertEqual((follower.steps[-1], situation.timer), (speed.USUAL, None))
        self.assertEqual(speed.QUIET, {"up_limit": 1024, "dl_limit": 1024})  # Not 0: qBittorrent's 0 is no limit

    def test_a_device_without_a_post_for_a_while_is_looked_up_in_jellyfin_s_sessions(self) -> None:
        follower = FakeFollower()
        situation = speed.Speed(follower)
        situation.post(post("PlaybackStart"))
        situation.post(post("PlaybackStart", device="phone"))
        with mock.patch.object(speed, "jellyfin_playing", return_value={"phone"}):
            situation.stale()  # The TV went away without a stop; the phone plays on
        self.assertEqual((set(situation.playback.until), follower.steps[-1]), ({"phone"}, speed.QUIET))
        self.assertIsNotNone(situation.timer)
        with mock.patch.object(speed, "jellyfin_playing", return_value=set()):
            situation.stale()
        self.assertEqual((situation.playback.until, follower.steps[-1], situation.timer), ({}, speed.USUAL, None))

    def test_the_webhook_s_posts_reach_the_main_loop(self) -> None:
        situation = speed.Speed(FakeFollower())
        server = speed.serve_playback(situation, port=0)
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/"
            for body in (b"not json", json.dumps(post("PlaybackStart")).encode()):
                urllib.request.urlopen(urllib.request.Request(url, body, {"Content-Type": "application/json"}),
                                       timeout=10).close()
            context, end = GLib.MainContext.default(), time.monotonic() + 10
            while not situation.playback.until and time.monotonic() < end:
                context.iteration(False)
                time.sleep(0.01)
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(set(situation.playback.until), {"tv"})
        if situation.timer is not None:
            GLib.source_remove(situation.timer)

    def test_the_mirror_points_the_webhook_at_this_service(self) -> None:
        self.assertEqual(mirror.PLAYBACK_WEBHOOK[1], speed.PLAYBACK_PORT)
        self.assertEqual(mirror.PLAYBACK_WEBHOOK[2], list(speed.PLAYBACK))

    def test_a_unit_s_state_is_read_once_then_followed(self) -> None:
        bus, states = FakeBus("activating"), []
        speed.follow_unit(bus, speed.UPKEEP, states.append)
        path = "/org/freedesktop/systemd1/unit/x86_2d64_2dsetup_2dhard_2ddrive_2dupkeep_2eservice"  # systemd's
        self.assertEqual(bus.calls, [("/org/freedesktop/systemd1", "Subscribe"), (path, "Get")])
        bus.change(path, SubState="running")  # Not its ActiveState
        bus.change(path, ActiveState="inactive")
        self.assertEqual(states, ["activating", "inactive"])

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
            self.assertEqual(speed.upkeep_running(state), running)

    def test_qbittorrent_s_log_says_when_its_web_interface_listens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "qbittorrent.log"
            path.write_text("(N) 2026-12-30T10:00:00 - WebUI: Now listening on IP: 127.0.0.1, port: 8085\n")
            tail = speed.LogTail(path)  # What was there before: an earlier run's
            self.assertFalse(tail.listening())
            with path.open("a") as log:
                log.write("(I) 2026-12-31T00:41:06 - IP banned by libtorrent.\n")
            self.assertFalse(tail.listening())
            path.rename(Path(tmp) / "qbittorrent.log.bak")  # Kept aside once full, a new one begun
            path.write_text("(N) 2026-12-31T00:18:07 - WebUI: Now listening on IP: 127.0.0.1, port: 8085\n")
            self.assertTrue(tail.listening())
            self.assertFalse(tail.listening())

    def test_a_login_qbittorrent_forgot_is_made_again(self) -> None:
        with FakeQBittorrent() as web, mock.patch.object(speed, "QBITTORRENT", web.url):
            client = speed.QBittorrent(web.password)
            web.forget_all()
            client.set_limits(speed.QUIET)
            self.assertEqual((web.logins, web.requests), (2, ["app/setPreferences"]))

    def test_no_jellyfin_here_is_not_playing(self) -> None:
        with mock.patch.object(speed, "JELLYFIN_KEY", Path("/nonexistent/api_key")):
            self.assertEqual(speed.jellyfin_playing(), set())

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
