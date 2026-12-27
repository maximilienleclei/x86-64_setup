import importlib
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from util.shell import PROJECT_ROOT
from util.testing import fake_build


plasma_settings = importlib.import_module("build.oe_configure_plasma_settings")
plasma_basics = importlib.import_module("build.oea_configure_plasma_basics")
sddm = importlib.import_module("build.oa_configure_sddm")


class SessionSystemConfigurationTests(unittest.TestCase):
    def test_dolphin_capacity_bars_keep_the_normal_palette_behavior(self) -> None:
        with fake_build() as build:
            plasma_basics._setup_plasma_basics("max", "desktop")
        commands = build.chroot_commands

        self.assertNotIn("ForegroundNegative", "\n".join(commands))

    def test_night_light_follows_the_sun_at_the_private_location(self) -> None:
        night = "sudo -u max kwriteconfig6 --file knighttimerc --group "
        with TemporaryDirectory() as directory:
            location = Path(directory) / "location.json"
            location.write_text('{"latitude": 12.345, "longitude": -67.891}')
            with patch.object(plasma_basics, "LOCATION", location), fake_build() as build:
                plasma_basics._setup_plasma_basics("max", "desktop")
            commands = build.chroot_commands
            self.assertIn(night + "General --key Source -- Location", commands)
            # Never looked up online.
            self.assertIn(night + "Location --key Automatic -- false", commands)
            self.assertIn(night + "Location --key Latitude -- 12.35", commands)
            self.assertIn(night + "Location --key Longitude -- -67.89", commands)
            # Without it, fixed times.
            with patch.object(plasma_basics, "LOCATION", Path(directory) / "none"), fake_build() as build:
                plasma_basics._setup_plasma_basics("max", "desktop")
            self.assertIn(night + "General --key Source -- Times", build.chroot_commands)

    def test_the_translucent_panel_theme_is_installed_and_used(self) -> None:
        theme = "usr/share/plasma/desktoptheme/breeze-translucent-panel"
        with fake_build() as build:
            plasma_basics._setup_plasma_basics("max", "desktop")
            root = build.root / theme
            background = (root / "translucent/widgets/panel-background.svg").read_text()
            self.assertEqual((root / "widgets/panel-background.svg").read_text(), background)
            # As translucent as the windows, with no edge line.
            self.assertIn("opacity:0.8;fill:currentColor", background)
            self.assertNotIn("opacity:0.85", background)
            self.assertNotIn('style="opacity:0.5"', background)
            # Popups, the start menu among them, are as translucent.
            popup = (root / "translucent/dialogs/background.svg").read_text()
            self.assertEqual((root / "dialogs/background.svg").read_text(), popup)
            # Next to a maximized window too: Plasma then takes the solid ones.
            self.assertEqual((root / "solid/dialogs/background.svg").read_text(), popup)
            self.assertIn("opacity:0.8;fill:currentColor", popup)
            self.assertNotIn("opacity:0.85", popup)
            # Next to a maximized window, the panel is as opaque as that window.
            covering = (root / "solid/widgets/panel-background.svg").read_text()
            self.assertIn("opacity:0.9;fill:currentColor", covering)
            self.assertNotIn("opacity:0.8;", covering)
            plasmarc = (root / "plasmarc").read_text()
            self.assertIn("[BlurBehindEffect]\nenabled=false", plasmarc)
            self.assertIn("[ContrastEffect]\nenabled=false", plasmarc)
            self.assertIn("[AdaptiveTransparency]\nenabled=true", plasmarc)
            self.assertIn('"Id": "breeze-translucent-panel"', (root / "metadata.json").read_text())
        self.assertIn(
            "sudo -u max kwriteconfig6 --file plasmarc --group Theme --key name breeze-translucent-panel",
            build.chroot_commands,
        )

    def test_the_game_fullscreen_script_is_installed_and_enabled(self) -> None:
        script = "usr/share/kwin/scripts/x86-64-setup-game-fullscreen"
        with fake_build() as build:
            plasma_basics._setup_plasma_basics("max", "desktop")
            root = build.root / script
            self.assertIn('"Id": "x86-64-setup-game-fullscreen"', (root / "metadata.json").read_text())
            main = (root / "contents/code/main.js").read_text()
            self.assertIn("window.fullScreen = true;", main)
            # Proton names a game's window steam_app_<id> when it knows its Steam app, else after its exe
            self.assertIn("/^steam_app_\\d+$/", main)
            self.assertIn("!WINDOWED.includes(name.toLowerCase())", main)  # OneShot plays with its window
            # A game that stays smaller: told to the interface, at its size in pixels (its ui/interface/game_window.py)
            window = PROJECT_ROOT / "config/app/Digital Play Interface/ui/interface/game_window.py"
            for name in ("org.x86_64_setup.DigitalPlayInterface", "/GameWindow", "org.x86_64_setup.GameWindow",
                         "TooSmall", "WindowOpened", "WindowClosed"):
                self.assertIn(name, main)
                self.assertIn(name, window.read_text())
        self.assertIn(
            "sudo -u max kwriteconfig6 --file kwinrc --group Plugins --key x86-64-setup-game-fullscreenEnabled true",
            build.chroot_commands,
        )

    def test_the_translucent_windows_script_is_installed_and_enabled(self) -> None:
        script = "usr/share/kwin/scripts/x86-64-setup-translucent-windows"
        with fake_build() as build:
            plasma_basics._setup_plasma_basics("max", "desktop")
            root = build.root / script
            self.assertIn('"Id": "x86-64-setup-translucent-windows"', (root / "metadata.json").read_text())
            main = (root / "contents/code/main.js").read_text()
            self.assertIn("const TRANSLUCENT = 0.8;", main)
            self.assertIn("const COVERING = BLUR ? 0.9 : 1;", main)
            # KDE's applications only, without those that show pictures.
            self.assertIn('const SOLID = ["org.kde.krita", "org.kde.krdc"];', main)
            self.assertIn('name.startsWith("org.kde.") || name === "systemsettings"', main)
            # The start menu has the setting the script turns its background solid with.
            menu = PROJECT_ROOT / "config/home/.local/share/plasma/plasmoids/org.prosume.plasma.kickoffflat/contents"
            self.assertIn('const START_MENU = "org.prosume.plasma.kickoffflat";', main)
            self.assertIn('const START_MENU_TITLE = "x86-64-setup start menu";', main)
            self.assertIn('value: "x86-64-setup start menu"', (menu / "ui/FullRepresentation.qml").read_text())
            # The effect knows the script's mark for a panel to draw solid.
            effect = PROJECT_ROOT / "config/system/Plasma/translucent_backgrounds/translucent_backgrounds.cpp"
            self.assertIn("const PANEL_SOLID = 0.98;", main)
            self.assertIn("PANEL_SOLID = 0.98;", effect.read_text())
            self.assertIn('menu.writeConfig("coverOpacity", ', main)
            self.assertIn('menu.writeConfig("frameOpacity", ', main)
            self.assertIn('<entry name="frameOpacity" type="Double">', (menu / "config/main.xml").read_text())
            self.assertIn(
                "value: Plasmoid.configuration.frameOpacity",
                (menu / "ui/FullRepresentation.qml").read_text(),
            )
            self.assertIn('<entry name="coverOpacity" type="Double">', (menu / "config/main.xml").read_text())
            self.assertIn(
                "opacity: Plasmoid.configuration.coverOpacity",
                (menu / "ui/FullRepresentation.qml").read_text(),
            )
            self.assertIn("panel.opacity = ", main)
            # A panel on a screen Plasma doesn't have crashes it (with every screen off).
            guard = "if (Math.max(panel.screen, 0) >= screenCount) {"
            self.assertLess(main.index(guard), main.index("panel.opacity = "))
        self.assertIn(
            "sudo -u max kwriteconfig6 --file kwinrc --group Plugins "
            "--key x86-64-setup-translucent-windowsEnabled true",
            build.chroot_commands,
        )
        self.assertIn(
            "sudo -u max kwriteconfig6 --file kwinrc --group Effect-blur --key BlurStrength 4",
            build.chroot_commands,
        )

    def test_windows_are_solid_over_others_where_kwin_cannot_blur(self) -> None:
        for host, blur in (("macbook", "false"), ("legion", "true")):
            with self.subTest(host=host), fake_build() as build:
                plasma_basics._setup_plasma_basics("max", host)
            self.assertIn(
                "sudo -u max kwriteconfig6 --file kwinrc "
                f"--group Script-x86-64-setup-translucent-windows --key Blur {blur}",
                build.chroot_commands,
            )

    def test_the_translucent_backgrounds_effect_is_built_and_enabled(self) -> None:
        source = "/var/tmp/x86-64-setup-translucent-backgrounds"
        with fake_build() as build:
            plasma_basics._setup_plasma_basics("max", "desktop")
            self.assertFalse(build.path(source).exists())
        commands = build.chroot_commands
        self.assertIn(f"cmake --build {source}/build", commands)
        self.assertIn(f"cmake --install {source}/build", commands)
        self.assertIn(
            "sudo -u max kwriteconfig6 --file kwinrc --group Plugins "
            "--key x86-64-setup-translucent-backgroundsEnabled true",
            commands,
        )
        # The plugin's file name is the name KWin enables it by.
        cmake = (PROJECT_ROOT / "config/system/Plasma/translucent_backgrounds/CMakeLists.txt").read_text()
        self.assertIn("kcoreaddons_add_plugin(x86-64-setup-translucent-backgrounds\n", cmake)

    def test_disables_idle_screen_locking(self) -> None:
        with fake_build() as build:
            plasma_settings._disable_idle_screen_lock("max")

        self.assertEqual(
            build.chroot_commands,
            [
                "sudo -u max kwriteconfig6 --file kscreenlockerrc "
                "--group Daemon --key Autolock false",
                "sudo -u max kwriteconfig6 --file kscreenlockerrc "
                "--group Daemon --key LockOnResume false",
            ],
        )

    def test_the_pointer_hides_when_the_mouse_rests_in_games(self) -> None:
        with fake_build() as build:
            plasma_basics._hide_idle_cursor("max")

        self.assertEqual(
            build.chroot_commands,
            [
                "sudo -u max kwriteconfig6 --file kwinrc --group Plugins --key hidecursorEnabled false",
                "sudo -u max kwriteconfig6 --file kwinrc --group Effect-hidecursor --key InactivityDuration 5",
                "sudo -u max kwriteconfig6 --file kwinrc --group Effect-hidecursor --key HideOnTyping false",
            ],
        )

    def test_macbook_power_events_shutdown_in_every_power_profile(self) -> None:
        with fake_build() as build:
            plasma_basics._setup_plasma_basics("max", "macbook")
        commands = build.chroot_commands

        power_commands = "\n".join(
            command for command in commands if "--file powerdevilrc" in command
        )
        for profile in ("AC", "Battery", "LowBattery"):
            self.assertIn(
                f"--group {profile} --group SuspendAndShutdown --key LidAction 8",
                power_commands,
            )
            self.assertIn(
                f"--group {profile} --group SuspendAndShutdown --key PowerButtonAction 8",
                power_commands,
            )

        self.assertNotIn("--key LidAction 1", power_commands)

    def test_supported_hosts_configure_cancelable_critical_battery_actions(self) -> None:
        expected_actions = {
            "deck": 1,
            "legion": 1,
            "macbook": 8,
        }
        for hostname, action in expected_actions.items():
            with fake_build() as build:
                plasma_basics._setup_plasma_basics("max", hostname)
            commands = build.chroot_commands

            self.assertTrue(
                any(
                    "--group BatteryManagement --key BatteryCriticalLevel 25" in command
                    for command in commands
                )
            )
            self.assertTrue(
                any(
                    f"--group BatteryManagement --key BatteryCriticalAction {action}"
                    in command
                    for command in commands
                )
            )

            profile_sleep_modes = [
                command
                for command in commands
                if "--key SleepMode 1" in command
            ]
            if hostname in ("deck", "legion"):
                self.assertEqual(len(profile_sleep_modes), 3)
            else:
                self.assertFalse(profile_sleep_modes)

    def test_desktop_does_not_configure_critical_battery_action(self) -> None:
        with fake_build() as build:
            plasma_basics._setup_plasma_basics("max", "desktop")
        commands = build.chroot_commands

        self.assertFalse(
            any("--group BatteryManagement" in command for command in commands)
        )

    def test_configures_sddm_autologin_with_session_filename(self) -> None:
        with fake_build() as build:
            build_root = build.root
            sddm.setup_sddm_autologin(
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
        with (project_root / "config/host/deck/deck.toml").open("rb") as stream:
            deck_config = tomllib.load(stream)

        self.assertEqual(
            deck_config.get("default_session", base_config["default_session"]),
            base_config["default_session"],
        )

    def test_deck_uses_the_repository_plasma_keyboard(self) -> None:
        project_root = Path(__file__).parents[1]
        with (project_root / "config/host/deck/deck.toml").open("rb") as stream:
            deck_config = tomllib.load(stream)

        self.assertIn("plasma-keyboard", deck_config["packages"]["extra"])
        self.assertNotIn("maliit-keyboard", deck_config["packages"]["extra"])

    def test_deck_virtual_keyboard_uses_the_plasma_desktop_entry(self) -> None:
        commands: list[str] = []
        with TemporaryDirectory() as temporary:
            with (
                patch.object(
                    sddm,
                    "build_path",
                    side_effect=lambda path: Path(temporary) / path.lstrip("/"),
                ),
                patch.object(sddm, "write_file"),
                patch.object(sddm, "chroot", side_effect=commands.append),
            ):
                sddm.setup_virtual_keyboard("max")

        self.assertTrue(
            any(
                "org.kde.plasma.keyboard.desktop" in command
                for command in commands
            )
        )
        self.assertFalse(any("maliit-keyboard" in command for command in commands))


if __name__ == "__main__":
    unittest.main()
