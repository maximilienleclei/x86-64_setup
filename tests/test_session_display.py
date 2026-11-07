import importlib
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


display = importlib.import_module("step.ob_configure_display")
plasma_settings = importlib.import_module("step.oe_configure_plasma_settings")
plasma_weather = importlib.import_module("step.od_configure_plasma_weather")


class SessionDisplayConfigurationTests(unittest.TestCase):
    def test_installs_desktop_aoc_brightness_service(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with patch.object(
                display,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ):
                display._setup_aoc_brightness("desktop")

            script = (
                build_root / "usr/local/bin/arch-setup-aoc-brightness"
            ).read_text()
            service = (
                build_root
                / "etc/systemd/user/arch-setup-aoc-brightness.service"
            ).read_text()
            wants_link = (
                build_root
                / "etc/systemd/user/default.target.wants/"
                "arch-setup-aoc-brightness.service"
            )
            wants_target = os.readlink(wants_link)
            subprocess.run(
                [
                    "bash",
                    "-n",
                    str(build_root / "usr/local/bin/arch-setup-aoc-brightness"),
                ],
                check=True,
            )

        self.assertIn('readonly target_label="Q27G3XMN"', script)
        self.assertIn("target_brightness=5000", script)
        self.assertIn("SetBrightness", script)
        self.assertIn("plasma-powerdevil.service", service)
        self.assertIn(
            "ExecStart=/usr/local/bin/arch-setup-aoc-brightness", service
        )
        self.assertEqual(wants_target, "../arch-setup-aoc-brightness.service")

    def test_does_not_install_aoc_brightness_service_on_other_hosts(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with patch.object(
                display,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ):
                display._setup_aoc_brightness("macbook")

            self.assertFalse(
                (build_root / "usr/local/bin/arch-setup-aoc-brightness").exists()
            )

    def test_configures_toronto_weather_widget(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with (
                patch.object(
                    plasma_weather,
                    "build_path",
                    side_effect=lambda path: build_root / path.lstrip("/"),
                ),
                patch.object(
                    plasma_settings,
                    "build_path",
                    side_effect=lambda path: build_root / path.lstrip("/"),
                ),
                patch.object(plasma_settings, "chroot"),
            ):
                plasma_weather._setup_weather_widget_repair("desktop")
                plasma_settings._setup_kde_settings("max", "desktop")

            weather_script = (
                build_root
                / "usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates/setup_weather_widget.js"
            ).read_text()
            weather_followup_script = (
                build_root
                / "usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates/setup_weather_widget_v2.js"
            ).read_text()
            weather_migration_script = (
                build_root
                / "usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates/setup_weather_widget_v3.js"
            ).read_text()
            weather_environment_canada_migration_script = (
                build_root
                / "usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates/setup_weather_widget_v4.js"
            ).read_text()
            weather_repair_script = (
                build_root / "usr/local/bin/arch-setup-weather-widget"
            )
            weather_service = (
                build_root
                / "etc/systemd/user/arch-setup-weather-widget.service"
            ).read_text()
            weather_wants_link = (
                build_root
                / "etc/systemd/user/graphical-session.target.wants/"
                "arch-setup-weather-widget.service"
            )
            weather_wants_target = os.readlink(weather_wants_link)
            subprocess.run(["bash", "-n", str(weather_repair_script)], check=True)
            weather_repair_script = weather_repair_script.read_text()

        self.assertIn('const weatherWidget = "org.kde.plasma.weather";', weather_script)
        for generated_script in (
            weather_script,
            weather_followup_script,
            weather_migration_script,
            weather_environment_canada_migration_script,
        ):
            self.assertIn('const weatherProvider = "envcan";', generated_script)
            self.assertIn(
                'const weatherPlaceDisplayName = "Toronto, ON";',
                generated_script,
            )
            self.assertIn(
                'const weatherPlaceInfo = "ON|s0000458";',
                generated_script,
            )
            self.assertNotIn("bbcukmet", generated_script)
        self.assertIn('writeEntry("showTemperatureInCompactMode", true)', weather_script)
        self.assertIn('writeEntry("showTemperatureInBadge", true)', weather_script)
        self.assertIn('writeConfig("extraItems", extraItems.join(","))', weather_script)

        self.assertIn('writeConfig("hiddenItems", hiddenItems.join(","))', weather_followup_script)
        self.assertIn('writeConfig("shownItems", shownItems.join(","))', weather_followup_script)
        self.assertIn('configureWeatherChildren(panel, widget)', weather_followup_script)
        self.assertIn('const weatherProvider = "envcan";', weather_repair_script)
        self.assertIn(
            'const weatherPlaceDisplayName = "Toronto, ON";',
            weather_repair_script,
        )
        self.assertIn(
            'const weatherPlaceInfo = "ON|s0000458";',
            weather_repair_script,
        )
        self.assertNotIn("bbcukmet", weather_repair_script)
        self.assertIn("for attempt in {1..90}", weather_repair_script)
        self.assertIn("org.kde.PlasmaShell.evaluateScript", weather_repair_script)
        self.assertIn('let result = "waiting";', weather_repair_script)
        self.assertIn('weather.writeConfig("placeInfo", weatherPlaceInfo)', weather_repair_script)
        self.assertIn('weather.writeConfig("showTemperatureInBadge", false)', weather_repair_script)
        self.assertIn('panel.addWidget(weatherWidget)', weather_repair_script)
        self.assertIn('for (const key of ["extraItems", "hiddenItems", "shownItems"])', weather_repair_script)
        self.assertIn(
            "/usr/bin/systemctl --user stop plasma-plasmashell.service",
            weather_repair_script,
        )
        self.assertIn(
            "/usr/bin/systemctl --user start plasma-plasmashell.service",
            weather_repair_script,
        )
        self.assertIn("--key AppletOrder", weather_repair_script)
        self.assertIn("for reload_attempt in {1..30}", weather_repair_script)
        self.assertIn(
            "ExecStart=/usr/local/bin/arch-setup-weather-widget",
            weather_service,
        )
        self.assertIn("TimeoutStartSec=150", weather_service)
        self.assertEqual(
            weather_wants_target, "../arch-setup-weather-widget.service"
        )

    def test_installs_weather_repair_for_deck(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with patch.object(
                plasma_weather,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ):
                plasma_weather._setup_weather_widget_repair("deck")

            weather_script = build_root / "usr/local/bin/arch-setup-weather-widget"
            weather_service = (
                build_root
                / "etc/systemd/user/arch-setup-weather-widget.service"
            )
            self.assertTrue(weather_script.exists())
            self.assertTrue(weather_service.exists())
            subprocess.run(["bash", "-n", str(weather_script)], check=True)


if __name__ == "__main__":
    unittest.main()
