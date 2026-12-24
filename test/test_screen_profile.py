import importlib.machinery
import os
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import time
import unittest


loader = importlib.machinery.SourceFileLoader(
    "screen_profile", str(Path(__file__).parents[1] / "config/home/.local/bin/screen-profile")
)
spec = importlib.util.spec_from_loader(loader.name, loader)
profile = importlib.util.module_from_spec(spec)
loader.exec_module(profile)


def edid(vendor, product, monitor_name):
    data = bytearray(128)
    data[:8] = b"\x00\xff\xff\xff\xff\xff\xff\x00"
    code = sum((ord(c) - 64) << shift for c, shift in zip(vendor, (10, 5, 0)))
    data[8:10] = code.to_bytes(2, "big")
    data[10:12] = product.to_bytes(2, "little")
    # The name goes in the third display descriptor, as on the TV.
    descriptor = bytes([0, 0, 0, 0xFC, 0]) + (monitor_name.encode() + b"\n").ljust(13, b" ")
    data[90:108] = descriptor
    return bytes(data)


def tv(name="HDMI-A-1", **settings):
    output = {
        "name": name, "connected": True, "enabled": True, "currentModeId": "6",
        "modes": [
            {"id": "1", "refreshRate": 60, "size": {"width": 3840, "height": 2160}},
            {"id": "6", "refreshRate": 119.88, "size": {"width": 3840, "height": 2160}},
            {"id": "13", "refreshRate": 119.88, "size": {"width": 1920, "height": 1080}},
        ],
        "scale": 3, "hdr": False, "wcg": False, "vrrPolicy": 0,
    }
    output.update(settings)
    return output


class SonyTVProfileTests(unittest.TestCase):
    def test_identifies_tv_by_name_whatever_its_product_id(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for connector, data in (
                ("card0-HDMI-A-1", edid("SNY", 58373, "SONY TV  *30")),
                ("card1-DP-2", edid("SNY", 45317, "SONY TV  *30")),
                ("card2-HDMI-A-2", edid("SNY", 12345, "SONY TV  *30")),
                ("card1-eDP-1", edid("SDC", 16923, "")),
                ("card0-DP-1", edid("SNY", 58373, "SDM-S205")),
            ):
                path = root / connector
                path.mkdir()
                (path / "edid").write_bytes(data)
            self.assertEqual(set(profile.tv_connectors(root)), {"HDMI-A-1", "DP-2", "HDMI-A-2"})

    def test_new_edid_is_a_new_appearance(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "card0-HDMI-A-1"
            path.mkdir()
            (path / "edid").write_bytes(edid("SNY", 58373, "SONY TV  *30"))
            before = profile.tv_connectors(Path(directory))
            (path / "edid").write_bytes(edid("SNY", 54277, "SONY TV  *30"))
            self.assertNotEqual(before, profile.tv_connectors(Path(directory)))

    def test_default_settings_get_the_whole_profile(self):
        outputs = [tv(scale=2.2, hdr=True, wcg=True, vrrPolicy=2, currentModeId="1",
                      **{"sdr-brightness": 500})]
        seen = set()
        once, checked = profile.desired_changes(outputs, {"HDMI-A-1": "a"}, seen)
        self.assertEqual(once, [
            "output.HDMI-A-1.mode.6",
            "output.HDMI-A-1.maxbpc.10",
            "output.HDMI-A-1.maxBrightnessOverride.1950",
            "output.HDMI-A-1.colorPowerTradeoff.preferAccuracy",
        ])
        self.assertEqual(checked, [
            "output.HDMI-A-1.scale.3",
            "output.HDMI-A-1.hdr.disable",
            "output.HDMI-A-1.wcg.disable",
            "output.HDMI-A-1.vrrpolicy.never",
        ])
        self.assertEqual(seen, {("HDMI-A-1", "a")})

    def test_once_settings_wait_for_the_next_appearance(self):
        seen = {("HDMI-A-1", "a")}
        once, checked = profile.desired_changes(
            [tv(currentModeId="1", hdr=True)], {"HDMI-A-1": "a"}, seen)
        self.assertEqual(once, [])
        self.assertEqual(checked, ["output.HDMI-A-1.hdr.disable"])

        once, _ = profile.desired_changes([tv()], {"HDMI-A-1": "b"}, seen)
        self.assertIn("output.HDMI-A-1.maxbpc.10", once)
        self.assertEqual(seen, {("HDMI-A-1", "b")})

    def test_a_tv_that_goes_away_is_set_up_again_when_it_returns(self):
        seen = {("HDMI-A-1", "a")}
        profile.desired_changes([tv(enabled=False)], {"HDMI-A-1": "a"}, seen)
        self.assertEqual(seen, set())

    def test_only_active_tv_gets_settings(self):
        outputs = [
            tv("DP-2", hdr=True),
            {"name": "eDP-1", "connected": True, "enabled": True, "hdr": False, "vrrPolicy": 0},
            tv("HDMI-A-1", enabled=False, hdr=False),
            tv("DP-3", connected=False, hdr=False),
        ]
        seen = {("DP-2", "a")}
        once, checked = profile.desired_changes(
            outputs, {"DP-2": "a", "HDMI-A-1": "b", "DP-3": "c"}, seen)
        self.assertEqual((once, checked), ([], ["output.DP-2.hdr.disable"]))

    def test_correct_settings_need_no_change(self):
        seen = {("HDMI-A-1", "a")}
        self.assertEqual(profile.desired_changes([tv()], {"HDMI-A-1": "a"}, seen), ([], []))

    def test_a_running_game_gets_hdr_wide_color_and_vrr(self):
        _, checked = profile.desired_changes([tv()], {"HDMI-A-1": "a"}, {("HDMI-A-1", "a")}, playing=True)
        self.assertEqual(checked, [
            "output.HDMI-A-1.hdr.enable",
            "output.HDMI-A-1.wcg.enable",
            "output.HDMI-A-1.sdr-brightness.250",
            "output.HDMI-A-1.vrrpolicy.automatic",
        ])
        in_game = tv(hdr=True, wcg=True, vrrPolicy=2, **{"sdr-brightness": 250})
        self.assertEqual(profile.desired_changes([in_game], {"HDMI-A-1": "a"}, {("HDMI-A-1", "a")}, playing=True), ([], []))

    def test_off_once_the_game_is_over(self):
        in_game = tv(hdr=True, wcg=True, vrrPolicy=2, **{"sdr-brightness": 250})
        _, checked = profile.desired_changes([in_game], {"HDMI-A-1": "a"}, {("HDMI-A-1", "a")})
        self.assertEqual(checked, [
            "output.HDMI-A-1.hdr.disable", "output.HDMI-A-1.wcg.disable", "output.HDMI-A-1.vrrpolicy.never",
        ])

    def test_game_running_needs_the_games_session_alive(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "game.pid"
            self.assertFalse(profile.game_running(marker))  # No game started
            marker.write_text(f"{os.getpid()}\n")  # A live process, not a session leader
            self.assertEqual(profile.game_running(marker), os.getsid(0) == os.getpid())
            marker.write_text("999999999\n")  # Gone
            self.assertFalse(profile.game_running(marker))

    def test_the_interface_names_the_same_file(self):
        interface = (Path(__file__).parents[1] / "config/app/Digital Play Interface/paths.py").read_text()
        self.assertIn(f'/ "{profile.RUNNING_GAME.name}"', interface)


AOC = profile.GAME_SCREENS[0]
PANEL = profile.GAME_SCREENS[1]


def screen(name="DP-1", **settings):
    output = {
        "name": name, "connected": True, "enabled": True, "currentModeId": "1", "priority": 1,
        "modes": [{"id": "1", "refreshRate": 144, "size": {"width": 3840, "height": 2160}}],
        "scale": 2, "hdr": False, "wcg": False, "vrrPolicy": 0, "sdr-brightness": 890,
    }
    output.update(settings)
    return output


class GameScreenTests(unittest.TestCase):
    def test_game_screens_are_known_by_maker_and_product(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for connector, data in (
                ("card1-DP-1", edid("AOC", 45862, "")),
                ("card1-eDP-1", edid("SDC", 16923, "")),
                ("card1-DP-2", edid("AOC", 1234, "")),  # Another AOC: not ours to set
                ("card0-HDMI-A-1", edid("SNY", 58373, "SONY TV  *30")),
            ):
                (root / connector).mkdir()
                (root / connector / "edid").write_bytes(data)
            found = profile.game_screen_connectors(root)
            self.assertEqual({name: s for name, (s, _) in found.items()}, {"DP-1": AOC, "eDP-1": PANEL})
            self.assertEqual(set(profile.tv_connectors(root)), {"HDMI-A-1"})

    def test_a_game_turns_on_hdr_wide_color_and_vrr_only(self):
        screens = {"DP-1": (AOC, "a")}
        seen = {("DP-1", "a")}
        _, checked = profile.desired_changes([screen()], {}, seen, playing=True, screens=screens)
        self.assertEqual(checked, [
            "output.DP-1.hdr.enable", "output.DP-1.wcg.enable", "output.DP-1.vrrpolicy.automatic"])
        on = screen(hdr=True, wcg=True, vrrPolicy=2)
        _, checked = profile.desired_changes([on], {}, seen, screens=screens)
        self.assertEqual(checked, [
            "output.DP-1.hdr.disable", "output.DP-1.wcg.disable", "output.DP-1.vrrpolicy.never"])

    def test_a_game_screen_is_set_up_when_it_appears(self):
        once, _ = profile.desired_changes([screen("eDP-1")], {}, set(), screens={"eDP-1": (PANEL, "p")})
        self.assertEqual(once, ["output.eDP-1.maxbpc.10", "output.eDP-1.maxBrightnessOverride.1100",
                                "output.eDP-1.maxAverageBrightnessOverride.500"])

    def test_the_laptop_panel_only_on_mains_power(self):
        screens, seen = {"eDP-1": (PANEL, "p")}, {("eDP-1", "p")}
        _, checked = profile.desired_changes([screen("eDP-1")], {}, seen, True, screens, mains=False)
        self.assertEqual(checked, [])
        _, checked = profile.desired_changes([screen("eDP-1")], {}, seen, True, screens, mains=True)
        self.assertIn("output.eDP-1.hdr.enable", checked)

    def test_a_screen_kde_gives_no_hdr_gets_vrr_alone(self):
        no_hdr = screen("eDP-1")
        del no_hdr["hdr"], no_hdr["wcg"]
        _, checked = profile.desired_changes([no_hdr], {}, {("eDP-1", "p")}, True, {"eDP-1": (PANEL, "p")})
        self.assertEqual(checked, ["output.eDP-1.vrrpolicy.automatic"])

    def test_mains_power(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertTrue(profile.on_mains(root))  # No charger: a desktop
            (root / "ADP0").mkdir()
            (root / "ADP0" / "type").write_text("Mains\n")
            (root / "ADP0" / "online").write_text("0\n")
            (root / "BAT0").mkdir()
            (root / "BAT0" / "type").write_text("Battery\n")
            self.assertFalse(profile.on_mains(root))
            (root / "ADP0" / "online").write_text("1\n")
            self.assertTrue(profile.on_mains(root))

    def test_started_by_the_interface_is_known_before_it_writes_its_file(self):
        with tempfile.TemporaryDirectory() as directory:
            marker, proc = Path(directory) / "game.pid", Path(directory) / "proc"
            leader = proc / str(os.getsid(0))
            leader.mkdir(parents=True)
            (leader / "cmdline").write_bytes(b"bash\0-c\0")
            self.assertFalse(profile.started_by_interface(marker, proc))
            marker.write_text(f"{os.getsid(0)}\n")
            self.assertTrue(profile.started_by_interface(marker, proc))
            marker.unlink()
            (leader / "cmdline").write_bytes(b"/usr/bin/kde-inhibit\0--power\0")
            self.assertTrue(profile.started_by_interface(marker, proc))


class HdrPerGameTests(unittest.TestCase):
    def test_a_game_without_hdr_gets_vrr_alone_but_on_the_tv(self):
        """The TV's VRR switched alone cost it the HDMI sound: there it goes with HDR."""
        _, checked = profile.desired_changes(
            [tv()], {"HDMI-A-1": "a"}, {("HDMI-A-1", "a")}, playing=True, hdr=False)
        self.assertEqual(checked, [])
        _, checked = profile.desired_changes(
            [screen()], {}, {("DP-1", "a")}, True, {"DP-1": (AOC, "a")}, hdr=False)
        self.assertEqual(checked, ["output.DP-1.vrrpolicy.automatic"])

    def test_hdr_off_when_the_hdr_game_gives_way_to_one_without(self):
        in_hdr = tv(hdr=True, wcg=True, vrrPolicy=2, **{"sdr-brightness": 250})
        _, checked = profile.desired_changes([in_hdr], {"HDMI-A-1": "a"}, {("HDMI-A-1", "a")}, True, hdr=False)
        self.assertEqual(checked, ["output.HDMI-A-1.hdr.disable", "output.HDMI-A-1.wcg.disable",
                                   "output.HDMI-A-1.vrrpolicy.never"])

    def test_the_hdr_game_is_the_running_one(self):
        with tempfile.TemporaryDirectory() as directory:
            game, marker = Path(directory) / "game.pid", Path(directory) / "hdr"
            session = os.getsid(0)
            game.write_text(f"{session}\n")
            self.assertFalse(profile.game_wants_hdr(marker, game))  # No note: no HDR
            marker.write_text(f"{session}\n")
            self.assertEqual(profile.game_wants_hdr(marker, game), profile.game_running(game))
            marker.write_text("999999999\n")  # An earlier game's
            self.assertFalse(profile.game_wants_hdr(marker, game))

    def test_retroarch_without_hdr_keeps_vrr(self):
        sdr = screen(vrrPolicy=2)  # As the profile leaves the AOC for a game without HDR
        got = settings(profile.retroarch_settings([sdr], {}, {"DP-1": (AOC, "a")}, True, True))
        self.assertEqual((got["video_hdr_enable"], got["vrr_runloop_enable"], got["video_fullscreen_x"]),
                         ("false", "true", "0"))


def settings(text):
    return dict(line.replace('"', "").split(" = ") for line in text.splitlines())


class RetroArchTests(unittest.TestCase):
    def test_hdr_and_vrr_on_the_tv_in_a_game(self):
        out = tv(hdr=True, wcg=True, vrrPolicy=2, priority=1, **{"sdr-brightness": 250})
        self.assertEqual(settings(profile.retroarch_settings([out], {"HDMI-A-1": "a"}, {}, True, True)), {
            "video_hdr_enable": "true", "video_hdr_expand_gamut": "false", "vrr_runloop_enable": "true",
            "video_fullscreen_x": "1280", "video_fullscreen_y": "720",  # Its logical size: 3840x2160 at 3
            "video_hdr_max_nits": "1950", "video_hdr_paper_white_nits": "250",
        })

    def test_none_of_them_outside_a_game(self):
        self.assertEqual(settings(profile.retroarch_settings([tv(priority=1)], {"HDMI-A-1": "a"}, {}, False, True)), {
            "video_hdr_enable": "false", "video_hdr_expand_gamut": "false", "vrr_runloop_enable": "false",
            "video_fullscreen_x": "0", "video_fullscreen_y": "0",
        })

    def test_the_main_screen_counts(self):
        outputs = [screen("DP-1", priority=2, hdr=True, vrrPolicy=2), screen("HDMI-A-2", priority=1)]
        got = settings(profile.retroarch_settings(outputs, {}, {"DP-1": (AOC, "a")}, True, True))
        self.assertEqual((got["video_hdr_enable"], got["vrr_runloop_enable"]), ("false", "false"))
        outputs[0]["priority"] = 0
        got = settings(profile.retroarch_settings(outputs, {}, {"DP-1": (AOC, "a")}, True, True))
        self.assertEqual((got["video_hdr_enable"], got["video_hdr_max_nits"], got["video_hdr_paper_white_nits"]),
                         ("true", "1090", "890"))

    def test_a_screen_of_no_profile_gets_no_vrr(self):
        """KDE's own default is automatic VRR: a Deck's or a MacBook's screen says so, without VRR."""
        own = screen("eDP-1", vrrPolicy=2)
        got = settings(profile.retroarch_settings([own], {}, {}, True, True))
        self.assertEqual((got["video_hdr_enable"], got["vrr_runloop_enable"]), ("false", "false"))

    def test_the_laptop_panel_on_battery_gets_neither(self):
        own = screen("eDP-1", hdr=True, vrrPolicy=2)
        got = settings(profile.retroarch_settings([own], {}, {"eDP-1": (PANEL, "p")}, True, False))
        self.assertEqual((got["video_hdr_enable"], got["vrr_runloop_enable"]), ("false", "false"))


if __name__ == "__main__":
    unittest.main()



class WatchTests(unittest.TestCase):
    """--watch waits for events: what it is told of wakes it, SETTLE_SECONDS after; nothing else does."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.marker, self.config = root / "game.pid", root / "kwinoutputconfig.json"
        self.events = profile.Events(files=(self.marker, self.config), marker=self.marker)
        self.events._udev_fd = lambda: None  # udev: no events in a test
        self.addCleanup(os.close, self.events.inotify)

    def waited(self, timeout):
        start = time.monotonic()
        self.events.wait(timeout=timeout)
        return time.monotonic() - start

    def test_kwin_writing_its_output_config_wakes_it(self):
        self.config.write_text("{}")
        self.assertLess(self.waited(10), 3)

    def test_another_file_in_the_folder_does_not(self):
        (Path(self.tmp.name) / "other").write_text("x")
        self.assertLess(self.waited(0.3), 0.8)  # Only the timeout ended it: no settling

    def test_the_game_ending_wakes_it_once(self):
        game = subprocess.Popen(["setsid", "sleep", "3"])
        self.addCleanup(game.wait)
        time.sleep(0.1)
        self.marker.write_text(f"{game.pid}\n")
        self.assertLess(self.waited(10), 3)  # The marker written
        self.assertLess(self.waited(10), 5)  # The game's end
        self.assertLess(self.waited(0.3), 0.8)  # Its zombie wakes nothing more

    def test_inotify_events_are_read_with_their_names(self):
        data = profile.INOTIFY_EVENT.pack(1, 8, 0, 16) + b"game.pid".ljust(16, b"\0") \
            + profile.INOTIFY_EVENT.pack(2, 8, 0, 0)
        self.assertEqual(profile.inotify_names(data), [(1, "game.pid"), (2, "")])
