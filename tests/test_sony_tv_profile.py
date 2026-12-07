import importlib.machinery
import importlib.util
from pathlib import Path
import tempfile
import unittest


loader = importlib.machinery.SourceFileLoader(
    "sony_tv_profile", str(Path(__file__).parents[1] / "home_file/all/.local/bin/sony-tv-profile")
)
spec = importlib.util.spec_from_loader(loader.name, loader)
profile = importlib.util.module_from_spec(spec)
loader.exec_module(profile)


class SonyTVProfileTests(unittest.TestCase):
    def test_identifies_tv_on_hdmi_or_displayport(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for connector, vendor, product in (
                ("card0-HDMI-A-1", "SNY", 58373),
                ("card1-DP-2", "SNY", 45317),
                ("card2-HDMI-A-2", "SNY", 54277),
                ("card1-eDP-1", "SDC", 16923),
                ("card0-DP-1", "SNY", 1234),
            ):
                path = root / connector
                path.mkdir()
                edid = bytearray(128)
                edid[:8] = b"\x00\xff\xff\xff\xff\xff\xff\x00"
                code = sum((ord(c) - 64) << shift for c, shift in zip(vendor, (10, 5, 0)))
                edid[8:10] = code.to_bytes(2, "big")
                edid[10:12] = product.to_bytes(2, "little")
                (path / "edid").write_bytes(edid)
            self.assertEqual(profile.tv_connectors(root), {"HDMI-A-1", "DP-2", "HDMI-A-2"})

    def test_only_active_tv_gets_settings(self):
        outputs = [
            {"name": "DP-2", "connected": True, "enabled": True, "hdr": False, "vrrPolicy": 1},
            {"name": "eDP-1", "connected": True, "enabled": True, "hdr": False, "vrrPolicy": 0},
            {"name": "HDMI-A-1", "connected": True, "enabled": False},
            {"name": "DP-3", "connected": False, "enabled": True},
        ]
        self.assertEqual(profile.desired_changes(outputs, {"DP-2", "HDMI-A-1", "DP-3"}),
                         ["output.DP-2.hdr.enable", "output.DP-2.vrrpolicy.automatic"])

    def test_correct_settings_need_no_change(self):
        outputs = [{"name": "HDMI-A-1", "connected": True, "enabled": True,
                    "hdr": True, "vrrPolicy": 2}]
        self.assertEqual(profile.desired_changes(outputs, {"HDMI-A-1"}), [])


if __name__ == "__main__":
    unittest.main()
