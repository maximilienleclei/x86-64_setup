import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


hardware = importlib.import_module("step.l_configure_hardware")


class BatteryChargeLauncherTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]

    def test_supported_hosts_have_battery_menu_entries(self) -> None:
        for hostname in ("deck", "legion", "macbook"):
            applications_dir = (
                self.project_root
                / f"home_file/{hostname}/.local/share/applications"
            )
            for limit in (80, 100):
                desktop = (
                    applications_dir / f"{limit}-percent-charge.desktop"
                ).read_text()
                self.assertIn(f"Name={limit}% Charge", desktop)
                self.assertIn(
                    f"Exec=/usr/local/bin/arch-setup-battery-charge {limit}",
                    desktop,
                )
                self.assertIn("Terminal=false", desktop)

    def test_desktop_does_not_get_battery_menu_entries(self) -> None:
        applications_dir = self.project_root / "home_file/desktop/.local/share/applications"
        self.assertFalse((applications_dir / "80-percent-charge.desktop").exists())
        self.assertFalse((applications_dir / "100-percent-charge.desktop").exists())

    def test_launcher_installs_with_root_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(
                hardware,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ):
                hardware._install_battery_charge_launcher()

            launcher = root / "usr/local/bin/arch-setup-battery-charge"
            self.assertEqual(launcher.stat().st_mode & 0o777, 0o755)
            content = launcher.read_text()
            for required in (
                "tlp fullcharge",
                "tlp setcharge",
                "steamdeck_hwmon",
                "max_battery_charge_level",
                "charge_control_end_threshold",
                "Long_Life",
                "conservation_mode",
            ):
                self.assertIn(required, content)


if __name__ == "__main__":
    unittest.main()
