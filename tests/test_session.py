import importlib
import os
import subprocess
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


display = importlib.import_module("step.ob_configure_display")
plasma_panel = importlib.import_module("step.oc_configure_plasma_panel")
plasma_weather = importlib.import_module("step.od_configure_plasma_weather")
plasma_settings = importlib.import_module("step.oe_configure_plasma_settings")
sddm = importlib.import_module("step.oa_configure_sddm")
gamemode = importlib.import_module("step.og_configure_gamemode")


class SessionConfigurationTests(unittest.TestCase):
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
                ["bash", "-n", str(build_root / "usr/local/bin/arch-setup-aoc-brightness")],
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
        self.assertIn('const weatherProvider = "envcan";', weather_script)
        self.assertIn('const weatherPlaceDisplayName = "Toronto, ON";', weather_script)
        self.assertIn('const weatherPlaceInfo = "ON|s0000458";', weather_script)
        self.assertIn('writeEntry("showTemperatureInCompactMode", true)', weather_script)
        self.assertIn('writeEntry("showTemperatureInBadge", true)', weather_script)
        self.assertIn('writeConfig("extraItems", extraItems.join(","))', weather_script)

        self.assertIn('writeConfig("hiddenItems", hiddenItems.join(","))', weather_followup_script)
        self.assertIn('writeConfig("shownItems", shownItems.join(","))', weather_followup_script)
        self.assertIn('const weatherPlaceInfo = "ON|s0000458";', weather_followup_script)
        self.assertIn('configureWeatherChildren(panel, widget)', weather_followup_script)
        self.assertIn("for attempt in {1..90}", weather_repair_script)
        self.assertIn('org.kde.PlasmaShell.evaluateScript', weather_repair_script)
        self.assertIn('print(configured ? "configured" : "waiting")', weather_repair_script)
        self.assertIn('writeEntry("placeInfo", weatherPlaceInfo)', weather_repair_script)
        self.assertIn(
            "ExecStart=/usr/local/bin/arch-setup-weather-widget",
            weather_service,
        )
        self.assertIn("TimeoutStartSec=100", weather_service)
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

    def test_removes_unused_tray_items_and_peek_desktop(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with patch.object(
                plasma_settings,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ), patch.object(plasma_settings, "chroot"):
                plasma_settings._setup_kde_settings("max", "desktop")

            cleanup_script = (
                build_root
                / "usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates/remove_unused_tray_items.js"
            ).read_text()

        for item in (
            "org.kde.plasma.clipboard",
            "org.kde.plasma.devicenotifier",
            "org.kde.plasma.vault",
            "org.kde.kscreen",
            "org.kde.plasma.printmanager",
        ):
            self.assertIn(item, cleanup_script)
        self.assertIn('widget.remove();', cleanup_script)
        self.assertIn('widget.type === "org.kde.plasma.showdesktop"', cleanup_script)

    def test_hides_media_controller_from_tray_overflow(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with patch.object(
                plasma_settings,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ), patch.object(plasma_settings, "chroot"):
                plasma_settings._setup_kde_settings("max", "desktop")

            media_controller_script = (
                build_root
                / "usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates/"
                "hide_media_controller.js"
            ).read_text()

        self.assertIn(
            'const mediaControllerWidget = "org.kde.plasma.mediacontroller";',
            media_controller_script,
        )
        self.assertIn('widget.readConfig("extraItems", "")', media_controller_script)
        self.assertIn(
            'widget.writeConfig("extraItems", remainingItems.join(","));',
            media_controller_script,
        )
        self.assertNotIn("widget.reloadConfig();", media_controller_script)

    def test_keeps_notifications_visible_in_tray(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with patch.object(
                plasma_settings,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ), patch.object(plasma_settings, "chroot"):
                plasma_settings._setup_kde_settings("max", "desktop")

            notification_script = (
                build_root
                / "usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates/keep_notifications_visible.js"
            ).read_text()

        self.assertIn('const notificationWidget = "org.kde.plasma.notifications";', notification_script)
        self.assertIn('widget.writeConfig("extraItems", extraItems.join(","))', notification_script)
        self.assertIn('widget.writeConfig("shownItems", shownItems.join(","))', notification_script)
        self.assertIn('widget.writeConfig("hiddenItems", hiddenItems.join(","))', notification_script)

    def test_keeps_power_management_visible_in_tray(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with patch.object(
                plasma_settings,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ), patch.object(plasma_settings, "chroot"):
                plasma_settings._setup_kde_settings("max", "desktop")

            power_script = (
                build_root
                / "usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates/keep_power_management_visible.js"
            ).read_text()

        self.assertIn('"org.kde.plasma.battery"', power_script)
        self.assertIn('"org.kde.plasma.brightness"', power_script)
        self.assertIn('widget.writeConfig("shownItems", shownItems.join(","))', power_script)
        self.assertIn('widget.reloadConfig();', power_script)

    def test_hides_power_management_on_desktop(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with patch.object(
                plasma_settings,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ), patch.object(plasma_settings, "chroot"):
                plasma_settings._setup_kde_settings("max", "desktop")

            power_script = (
                build_root
                / "usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates/"
                "hide_power_management.js"
            )
            self.assertTrue(power_script.exists())
            power_script = power_script.read_text()

        self.assertIn(
            'const powerManagementWidget = "org.kde.plasma.battery";',
            power_script,
        )
        self.assertIn('widget.readConfig(key, "")', power_script)
        self.assertIn('for (const key of ["extraItems", "hiddenItems", "shownItems"])', power_script)
        self.assertIn(
            'widget.writeConfig(key, remainingItems.join(","));',
            power_script,
        )
        self.assertNotIn("widget.reloadConfig();", power_script)

    def test_does_not_hide_power_management_on_non_desktop_hosts(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with patch.object(
                plasma_settings,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ), patch.object(plasma_settings, "chroot"):
                plasma_settings._setup_kde_settings("max", "legion")

            power_script = (
                build_root
                / "usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates/"
                "hide_power_management.js"
            )

        self.assertFalse(power_script.exists())

    def test_keeps_kdeconnect_visible_in_tray(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with patch.object(
                plasma_settings,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ), patch.object(plasma_settings, "chroot"):
                plasma_settings._setup_kde_settings("max", "desktop")

            kdeconnect_script = (
                build_root
                / "usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates/"
                "keep_kdeconnect_visible.js"
            ).read_text()

        self.assertIn('const kdeConnectWidget = "org.kde.kdeconnect";', kdeconnect_script)
        self.assertIn('widget.writeConfig("extraItems", extraItems.join(","))', kdeconnect_script)
        self.assertIn('widget.writeConfig("shownItems", shownItems.join(","))', kdeconnect_script)
        self.assertIn('widget.writeConfig("hiddenItems", hiddenItems.join(","))', kdeconnect_script)
        self.assertIn('widget.reloadConfig();', kdeconnect_script)


    def test_installs_idempotent_plasma_panel_repair(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            legacy_wants_dir = (
                build_root / "etc/systemd/user/default.target.wants"
            )
            legacy_wants_dir.mkdir(parents=True)
            legacy_link = legacy_wants_dir / "arch-setup-plasma-panel.service"
            legacy_link.symlink_to("../arch-setup-plasma-panel.service")
            with patch.object(
                plasma_panel,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ):
                plasma_panel._setup_plasma_panel_repair("desktop")

            display_ready_script = (
                build_root / "usr/local/bin/arch-setup-plasma-display-ready"
            )
            repair_script = (
                build_root / "usr/local/bin/arch-setup-plasma-panel"
            )
            kscreen_dropin = (
                build_root
                / "etc/systemd/user/plasma-kscreen.service.d/"
                "arch-setup-display-order.conf"
            ).read_text()
            plasmashell_dropin = (
                build_root
                / "etc/systemd/user/plasma-plasmashell.service.d/"
                "arch-setup-display-order.conf"
            ).read_text()
            service = (
                build_root
                / "etc/systemd/user/arch-setup-plasma-panel.service"
            ).read_text()
            wants_link = (
                build_root
                / "etc/systemd/user/graphical-session.target.wants/"
                "arch-setup-plasma-panel.service"
            )
            wants_target = os.readlink(wants_link)
            subprocess.run(["bash", "-n", str(display_ready_script)], check=True)
            subprocess.run(["bash", "-n", str(repair_script)], check=True)
            display_ready_script = display_ready_script.read_text()
            repair_script = repair_script.read_text()
            legacy_link_remaining = legacy_link.is_symlink()

        self.assertIn('"$runtime_dir"/wayland-*', display_ready_script)
        self.assertIn("QT_QPA_PLATFORM=wayland", display_ready_script)
        self.assertIn("for attempt in {1..20}", display_ready_script)
        self.assertIn("kscreen-doctor --json", repair_script)
        self.assertIn('readonly target_output="DP-1"', repair_script)
        self.assertIn("new Panel", repair_script)
        self.assertIn('panel.addWidget("org.kde.plasma.icontasks")', repair_script)
        self.assertIn("panel.screen = targetScreen;", repair_script)
        self.assertIn('panel.location = "bottom";', repair_script)
        self.assertIn("panel.floating = false;", repair_script)
        self.assertIn("panel.length >= 100", repair_script)
        self.assertIn("systemctl --user restart plasma-plasmashell.service", repair_script)
        self.assertIn(
            "After=graphical-session.target plasma-kscreen.service "
            "plasma-plasmashell.service",
            service,
        )
        self.assertIn(
            "ExecStart=/usr/local/bin/arch-setup-plasma-panel", service
        )
        self.assertIn("TimeoutStartSec=150", service)
        self.assertEqual(wants_target, "../arch-setup-plasma-panel.service")
        self.assertFalse(legacy_link_remaining)
        self.assertIn("After=plasma-kwin_wayland.service", kscreen_dropin)
        self.assertIn(
            "After=plasma-kwin_wayland.service plasma-kscreen.service",
            plasmashell_dropin,
        )
        self.assertIn(
            "ExecStartPre=/usr/local/bin/arch-setup-plasma-display-ready",
            plasmashell_dropin,
        )

    def test_installs_plasma_panel_repair_for_deck(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with patch.object(
                plasma_panel,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ):
                plasma_panel._setup_plasma_panel_repair("deck")

            display_ready_script = (
                build_root / "usr/local/bin/arch-setup-plasma-display-ready"
            )
            repair_script = build_root / "usr/local/bin/arch-setup-plasma-panel"
            self.assertTrue(display_ready_script.exists())
            self.assertTrue(repair_script.exists())
            self.assertIn('readonly target_output=""', repair_script.read_text())
            subprocess.run(["bash", "-n", str(display_ready_script)], check=True)
            subprocess.run(["bash", "-n", str(repair_script)], check=True)

    def test_replaces_stock_launcher_with_custom_launcher(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with patch.object(
                plasma_settings,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ), patch.object(plasma_settings, "chroot"):
                plasma_settings._setup_kde_settings("max", "desktop")

            launcher_script = (
                build_root
                / "usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates/"
                "use_flat_application_launcher_replace.js"
            ).read_text()

        self.assertIn('const defaultLauncher = "org.kde.plasma.kickoff";', launcher_script)
        self.assertIn('const flatLauncher = "org.prosume.plasma.kickoffflat";', launcher_script)
        self.assertIn('const plasmaConfig = ConfigFile("plasma-org.kde.plasma.desktop-appletsrc", "Containments");', launcher_script)
        self.assertIn('const configuredOrder = generalConfig.readEntry("AppletOrder", "");', launcher_script)
        self.assertIn("const launchers = panel.widgets(defaultLauncher);", launcher_script)
        self.assertIn("const oldOrder = readAppletOrder(panel);", launcher_script)
        self.assertIn("const replacement = panel.addWidget(flatLauncher);", launcher_script)
        self.assertIn('if (String(widgetId) === String(launcher.id)) {', launcher_script)
        self.assertIn('desiredOrder.push(String(replacement.id));', launcher_script)
        self.assertIn("launcher.remove();", launcher_script)
        self.assertIn('generalConfig.writeEntry("AppletOrder", order.join(";"));', launcher_script)
        self.assertNotIn('writeEntry("plugin", flatLauncher)', launcher_script)

    def test_disables_idle_screen_locking(self) -> None:
        with patch.object(plasma_settings, "chroot") as chroot:
            plasma_settings._disable_idle_screen_lock("max")

        self.assertEqual(
            [call.args[0] for call in chroot.call_args_list],
            [
                "sudo -u max kwriteconfig6 --file kscreenlockerrc "
                "--group Daemon --key Autolock false",
                "sudo -u max kwriteconfig6 --file kscreenlockerrc "
                "--group Daemon --key LockOnResume false",
            ],
        )

    def test_configures_sddm_autologin_with_session_filename(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with patch.object(
                sddm,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ):
                sddm._setup_sddm_autologin(
                    "max", "/usr/share/wayland-sessions/plasma.desktop"
                )

            self.assertEqual(
                (build_root / "etc/sddm.conf.d/autologin.conf").read_text(),
                "[Autologin]\nUser=max\nSession=plasma.desktop\n",
            )

    def test_deck_uses_the_shared_plasma_session(self) -> None:
        project_root = Path(__file__).parents[1]
        with (project_root / "config/base.toml").open("rb") as stream:
            base_config = tomllib.load(stream)
        with (project_root / "config/host/deck.toml").open("rb") as stream:
            deck_config = tomllib.load(stream)

        self.assertEqual(
            deck_config.get("default_session", base_config["default_session"]),
            base_config["default_session"],
        )

    def test_removes_legacy_deck_gamemode_session(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            legacy_script = build_root / "usr/local/bin/gamemode-session"
            legacy_desktop = (
                build_root / "usr/share/wayland-sessions/gamemode.desktop"
            )
            legacy_script.parent.mkdir(parents=True)
            legacy_desktop.parent.mkdir(parents=True)
            legacy_script.write_text("legacy Deck gamescope session\n")
            legacy_desktop.write_text("legacy desktop entry\n")

            with patch.object(
                gamemode,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ):
                gamemode._setup_gamemode_sessions("deck", "max")

            self.assertFalse(legacy_script.exists())
            self.assertFalse(legacy_desktop.exists())

    def test_gamemode_sessions_use_the_installed_steam_launcher(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with patch.object(
                gamemode,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ):
                gamemode._setup_desktop_gamemode_sessions("max")

            generated_scripts = (
                build_root / "usr/local/bin/gamemode-aoc",
                build_root / "usr/local/bin/gamemode-tv",
            )

            for path in generated_scripts:
                content = path.read_text()
                self.assertIn("/usr/local/bin/arch-setup-steam", content)
                self.assertNotIn("video_game", content)


if __name__ == "__main__":
    unittest.main()
