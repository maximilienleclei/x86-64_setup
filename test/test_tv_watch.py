"""config/host/legion/tv_watch.py: the log of the Sony TV's connection, and its install on legion only."""

import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

from util.testing import fake_build

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("tv_watch", ROOT / "config/host/legion/tv_watch.py")
tv_watch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tv_watch)


def edid(maker: str, product: int, name: str) -> bytes:
    block = bytearray(128)
    word = sum((ord(c) - 64) << shift for c, shift in zip(maker, (10, 5, 0)))
    block[8:10] = word.to_bytes(2, "big")
    block[10:12] = product.to_bytes(2, "little")
    block[54:59] = b"\0\0\0\xfc\0"
    block[59:59 + len(name) + 1] = name.encode() + b"\n"
    return bytes(block)


class TvWatchTests(unittest.TestCase):
    def test_an_edid_names_its_maker_product_and_monitor(self) -> None:
        self.assertEqual(tv_watch.edid_summary(edid("SNY", 0xD405, "SONY TV  *30")), "SNY d405 SONY TV  *30")
        self.assertEqual(tv_watch.edid_summary(b""), "")

    def test_the_tvs_report_is_read(self) -> None:
        state = tv_watch.parse_tv([
            "1200.5 4000.1", "38.30 37.31 26.75 3/389 9011", "MemAvailable:    1338284 kB", "video 3358 0 25969",
            "kernel_panic,oomdlockup:_hung_tasks", "kernel_panic,oomdlockup:_hung_tasks,1796843678",
        ])
        self.assertEqual(state["video"], (3358, 25969))
        self.assertEqual(state["load"], 38.3)
        self.assertEqual(state["memory_kb"], 1338284)
        self.assertEqual(state["reason"], "kernel_panic,oomdlockup:_hung_tasks")
        self.assertIn("1796843678", state["history"])

    def test_the_video_threads_share_of_a_core_between_readings(self) -> None:
        before = {"video": (3358, 1000), "read_at": 100.0}
        self.assertAlmostEqual(tv_watch.video_share(before, {"video": (3358, 1600), "read_at": 160.0}), 0.1)
        self.assertIsNone(tv_watch.video_share(None, before))  # No earlier reading
        self.assertIsNone(tv_watch.video_share(before, {"video": (4000, 10), "read_at": 160.0}))  # The TV restarted
        self.assertIsNone(tv_watch.video_share(before, {"video": None, "read_at": 160.0}))

    def test_a_restart_is_a_later_start_not_clock_jitter(self) -> None:
        self.assertFalse(tv_watch.restarted(None, 1000.0))
        self.assertFalse(tv_watch.restarted(1000.0, 1001.5))
        self.assertTrue(tv_watch.restarted(1000.0, 5000.0))

    def test_the_tvs_signal_on_legions_input_is_read(self) -> None:
        lines = [
            "  mWakefulness=Awake",
            "    mResumedActivity: ActivityRecord{e825649 u0 com.sony.dtv.tvx/.MainActivity t10808}",
            "      inputId: com.sony.dtv.tvinput.external/.ExternalTvInputService/HW4",
            "12-13 19:49:40.725  4069  4069 I SonySystemService: PictureOffController stop:",
            "12-13 19:57:30.727  5216  5216 D Tvx-TvPlayer: [TvApiTvInputConfig] onSignalStatusChanged screen: 0 "
            "video: true audio: true scrambled: false",
            "12-13 19:57:33.696  5216  5216 D Tvx-TvPlayer: [TvApiTvInputConfig] onSignalStatusChanged screen: 0 "
            "video: false audio: false scrambled: false",
        ]
        state = tv_watch.parse_signal(lines)
        self.assertEqual(state, {"on_legion": True, "video": False, "picture_off": ("stop", "12-13 19:49:40.725")})
        self.assertFalse(tv_watch.parse_signal([lines[0], lines[1], lines[2].replace("HW4", "HW3")])["on_legion"])
        self.assertFalse(tv_watch.parse_signal(["  mWakefulness=Asleep", *lines[1:]])["on_legion"])
        self.assertIsNone(tv_watch.parse_signal(lines[:3])["video"])  # No report left in the TV's log
        back = "12-13 20:32:42.952  5046  5046 I Tvx-TvPlayer: [NoSignalWallPaper] End no signal wallpaper animation"
        self.assertTrue(tv_watch.parse_signal([*lines, back])["video"])
        gone = "12-13 19:57:33.728  5216  5216 I Tvx-TvPlayer: [NoSignalWallPaper] Start no signal wallpaper animation."
        self.assertFalse(tv_watch.parse_signal([*lines, back, gone])["video"])

    def _check(self, watch, video: bool | None, at: float, screen_on: bool = True) -> list:
        state = {"on_legion": True, "video": video, "picture_off": None}
        with (
            patch.object(tv_watch, "read_signal", return_value=state),
            patch.object(tv_watch, "legion_screen_on", return_value=screen_on),
            patch.object(tv_watch, "display_tv") as display_tv,
            patch.object(tv_watch.time, "monotonic", return_value=at),
            patch.object(tv_watch, "log"),
        ):
            watch.check_signal()
        return [c.args for c in display_tv.call_args_list]

    def test_no_signal_from_legion_brings_its_panel_on_and_restarts_hdmi(self) -> None:
        with patch.object(tv_watch, "connectors", return_value={}):
            watch = tv_watch.Watch()
        self.assertEqual(self._check(watch, False, 100.0), [])
        self.assertEqual(self._check(watch, False, 110.0), [])  # A new mode takes the TV a few seconds
        self.assertEqual(self._check(watch, False, 121.0), [("--no-signal", "--recover")])
        self.assertEqual(self._check(watch, False, 136.0), [])  # Once a minute at most
        self.assertEqual(self._check(watch, False, 182.0), [("--no-signal", "--recover")])
        self.assertEqual(self._check(watch, True, 197.0), [("--signal",)])
        self.assertEqual(self._check(watch, True, 212.0), [])

    def test_legions_screen_off_on_purpose_is_left_alone(self) -> None:
        with patch.object(tv_watch, "connectors", return_value={}):
            watch = tv_watch.Watch()
        for at in (100.0, 130.0, 160.0):
            self.assertEqual(self._check(watch, False, at, screen_on=False), [])
        self.assertEqual(self._check(watch, None, 200.0), [])  # No signal report left: nothing known

    def test_the_tv_is_looked_for_among_the_adb_devices_announced(self) -> None:
        services = (
            "List of discovered mdns services\n"
            "adb-39191FDJH003JE-8fGNet\t_adb._tcp\t192.168.2.25:5555\n"
            "adb-20b6bf003160206-MQiXeF\t_adb-tls-connect._tcp\t192.168.2.26:39063\n"
            "adb-20b6bf003160206\t_adb._tcp\t192.168.2.26:5555\n"
        )
        self.assertEqual(tv_watch.adb_addresses(services), ["192.168.2.25:5555", "192.168.2.26:5555"])

    def test_only_legion_runs_it_with_its_session(self) -> None:
        import build.lf_watch_legion_tv as step
        with fake_build() as build:
            step.setup_tv_watch()
            self.assertTrue(build.path("/usr/local/bin/x86-64-setup-tv-watch").is_file())
            link = build.path("/etc/systemd/user/plasma-workspace.target.wants/x86-64-setup-tv-watch.service")
            self.assertEqual(str(link.readlink()), "/etc/systemd/user/x86-64-setup-tv-watch.service")
        hardware = (ROOT / "build/l_configure_hardware.py").read_text()
        legion = hardware[hardware.index('if hostname == "legion":'):hardware.index('if hostname == "deck":')]
        self.assertIn("legion_tv.setup_tv_watch()", legion)


if __name__ == "__main__":
    unittest.main()
