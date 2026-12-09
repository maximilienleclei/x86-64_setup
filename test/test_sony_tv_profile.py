import importlib.machinery
import os
import importlib.util
from pathlib import Path
import tempfile
import unittest


loader = importlib.machinery.SourceFileLoader(
    "sony_tv_profile", str(Path(__file__).parents[1] / "config/home/.local/bin/sony-tv-profile")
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


if __name__ == "__main__":
    unittest.main()
