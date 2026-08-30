import json
import unittest
from pathlib import Path


class ProtonVPNTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]
    settings_path = (
        project_root
        / "home_file/all/app/ProtonVPN/.config/Proton/VPN/settings.json"
    )

    def test_default_settings_disable_kill_switch_and_exclude_required_apps(self) -> None:
        settings = json.loads(self.settings_path.read_text())
        split_tunneling = settings["features"]["split_tunneling"]
        excluded_apps = split_tunneling["config_by_mode"]["exclude"]["app_paths"]

        self.assertEqual(settings["killswitch"], 0)
        self.assertTrue(split_tunneling["enabled"])
        self.assertEqual(split_tunneling["mode"], "exclude")
        self.assertIn("/opt/brave-bin/brave", excluded_apps)
        self.assertIn("/opt/forticlient", excluded_apps)
        self.assertIn("/usr/bin/ssh", excluded_apps)


if __name__ == "__main__":
    unittest.main()
