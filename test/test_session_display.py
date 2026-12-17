import importlib
import os
import subprocess
import unittest

from util.testing import fake_build


display = importlib.import_module("build.ob_configure_display")
plasma_display = importlib.import_module("build.oca_configure_plasma_display")
plasma_settings = importlib.import_module("build.oe_configure_plasma_settings")
plasma_weather = importlib.import_module("build.od_configure_plasma_weather")


class SessionDisplayConfigurationTests(unittest.TestCase):
    def test_installs_desktop_aoc_brightness_service(self) -> None:
        with fake_build() as build:
            build_root = build.root
            display.setup_aoc_brightness("desktop")

            script = (
                build_root / "usr/local/bin/x86-64-setup-aoc-brightness"
            ).read_text()
            service = (
                build_root
                / "etc/systemd/user/x86-64-setup-aoc-brightness.service"
            ).read_text()
            wants_link = (
                build_root
                / "etc/systemd/user/graphical-session.target.wants/"
                "x86-64-setup-aoc-brightness.service"
            )
            wants_target = os.readlink(wants_link)
            subprocess.run(
                [
                    "bash",
                    "-n",
                    str(build_root / "usr/local/bin/x86-64-setup-aoc-brightness"),
                ],
                check=True,
            )

        self.assertIn('readonly target_label="Q27G3XMN"', script)
        self.assertIn("target_brightness=5000", script)
        self.assertIn("SetBrightness", script)
        self.assertIn("After=plasma-powerdevil.service", service)
        # Pulling PowerDevil in from default.target starts it before KWin.
        self.assertNotIn("Wants=plasma-powerdevil.service", service)
        self.assertIn("WantedBy=graphical-session.target", service)
        self.assertIn(
            "ExecStart=/usr/local/bin/x86-64-setup-aoc-brightness", service
        )
        self.assertEqual(wants_target, "../x86-64-setup-aoc-brightness.service")

    def test_does_not_install_aoc_brightness_service_on_other_hosts(self) -> None:
        with fake_build() as build:
            build_root = build.root
            display.setup_aoc_brightness("macbook")

            self.assertFalse(
                (build_root / "usr/local/bin/x86-64-setup-aoc-brightness").exists()
            )

    def test_retroarch_opens_on_the_desktops_aoc(self) -> None:
        with fake_build() as build:
            display.setup_kwin_rules("max", "desktop")
            commands = [c for c in build.chroot_commands if "kwinrulesrc" in c]
            self.assertIn("sudo -u max kwriteconfig6 --file kwinrulesrc --group 2 --key wmclass 'retroarch'", commands)
            self.assertIn("sudo -u max kwriteconfig6 --file kwinrulesrc --group 2 --key position '1280,0'", commands)
            self.assertIn("sudo -u max kwriteconfig6 --file kwinrulesrc --group 2 --key positionrule '2'", commands)
            self.assertIn("sudo -u max kwriteconfig6 --file kwinrulesrc --group General --key rules 1,2", commands)
            self.assertIn("sudo -u max kwriteconfig6 --file kwinrulesrc --group General --key count 2", commands)

    def test_only_the_desktop_gets_the_retroarch_rule(self) -> None:
        with fake_build() as build:
            display.setup_kwin_rules("max", "legion")
            commands = [c for c in build.chroot_commands if "kwinrulesrc" in c]
            self.assertFalse(any("retroarch" in c for c in commands))
            self.assertIn("sudo -u max kwriteconfig6 --file kwinrulesrc --group General --key rules 1", commands)

    def test_plasma_draws_its_windows_one_at_a_time(self) -> None:
        with fake_build() as build:
            plasma_display.setup_plasma_render_loop()
            dropin = build.path(
                "/etc/systemd/user/plasma-plasmashell.service.d/x86-64-setup-render-loop.conf"
            ).read_text()
        self.assertEqual(dropin, "[Service]\nEnvironment=QSG_RENDER_LOOP=basic\n")

    def test_the_tv_screensaver_stays_above_on_every_host(self) -> None:
        for host in ("desktop", "legion", "macbook", "deck"):
            with fake_build() as build:
                display.setup_kwin_rules("max", host)
                commands = [c for c in build.chroot_commands if "kwinrulesrc" in c]
                self.assertIn(
                    "sudo -u max kwriteconfig6 --file kwinrulesrc --group 1 --key wmclass 'x86-64-setup-tv-screensaver'",
                    commands)
                self.assertIn("sudo -u max kwriteconfig6 --file kwinrulesrc --group 1 --key aboverule '2'", commands)

    def test_configures_toronto_weather_widget(self) -> None:
        with fake_build() as build:
            build_root = build.root
            plasma_weather.setup_weather_widget_repair("desktop")
            plasma_settings.setup_kde_settings("max", "desktop")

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
                build_root / "usr/local/bin/x86-64-setup-weather-widget"
            )
            weather_service = (
                build_root
                / "etc/systemd/user/x86-64-setup-weather-widget.service"
            ).read_text()
            weather_wants_link = (
                build_root
                / "etc/systemd/user/graphical-session.target.wants/"
                "x86-64-setup-weather-widget.service"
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
        # Plasma writes the tray's child applets to disk only when the shell
        # stops: a still-missing applet restarts it once.
        self.assertIn('"$flushed" -eq 0', weather_repair_script)
        self.assertIn("org.kde.PlasmaShell.evaluateScript", weather_repair_script)
        self.assertIn('print(configured ? "configured" : "waiting")', weather_repair_script)
        self.assertIn('writeEntry("placeInfo", weatherPlaceInfo)', weather_repair_script)
        self.assertIn(
            "/usr/bin/systemctl --user restart plasma-plasmashell.service",
            weather_repair_script,
        )
        self.assertIn("for _ in {1..30}", weather_repair_script)
        self.assertIn(
            "ExecStart=/usr/local/bin/x86-64-setup-weather-widget",
            weather_service,
        )
        self.assertIn("TimeoutStartSec=150", weather_service)
        self.assertEqual(
            weather_wants_target, "../x86-64-setup-weather-widget.service"
        )

    def test_installs_weather_repair_for_deck(self) -> None:
        with fake_build() as build:
            build_root = build.root
            plasma_weather.setup_weather_widget_repair("deck")

            weather_script = build_root / "usr/local/bin/x86-64-setup-weather-widget"
            weather_service = (
                build_root
                / "etc/systemd/user/x86-64-setup-weather-widget.service"
            )
            self.assertTrue(weather_script.exists())
            self.assertTrue(weather_service.exists())
            subprocess.run(["bash", "-n", str(weather_script)], check=True)


if __name__ == "__main__":
    unittest.main()
