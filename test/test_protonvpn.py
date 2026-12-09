import json
import unittest
from pathlib import Path


class ProtonVPNTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]
    settings_path = (
        project_root
        / "config/home/all/app/Proton VPN/.config/Proton/VPN/settings.json"
    )

    def test_default_settings_enable_standard_kill_switch_without_split_tunneling(self) -> None:
        settings = json.loads(self.settings_path.read_text())
        split_tunneling = settings["features"]["split_tunneling"]
        excluded_apps = split_tunneling["config_by_mode"]["exclude"]["app_paths"]

        self.assertEqual(settings["killswitch"], 1)
        self.assertFalse(split_tunneling["enabled"])
        self.assertEqual(excluded_apps, [])


if __name__ == "__main__":
    unittest.main()
