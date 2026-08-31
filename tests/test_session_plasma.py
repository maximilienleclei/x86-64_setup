import importlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


plasma_settings = importlib.import_module("step.oe_configure_plasma_settings")


class PlasmaSessionConfigurationTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
