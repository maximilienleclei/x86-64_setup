import importlib
import os
import subprocess
import unittest

from util.testing import fake_build


plasma_panel = importlib.import_module("build.oc_configure_plasma_panel")


class PlasmaPanelRepairTests(unittest.TestCase):
    def test_installs_idempotent_plasma_panel_repair(self) -> None:
        with fake_build() as build:
            build_root = build.root
            legacy_wants_dir = (
                build_root / "etc/systemd/user/default.target.wants"
            )
            legacy_wants_dir.mkdir(parents=True)
            legacy_link = legacy_wants_dir / "x86-64-setup-plasma-panel.service"
            legacy_link.symlink_to("../x86-64-setup-plasma-panel.service")
            plasma_panel.setup_plasma_panel_repair("desktop")

            display_ready_script = (
                build_root / "usr/local/bin/x86-64-setup-plasma-display-ready"
            )
            repair_script = (
                build_root / "usr/local/bin/x86-64-setup-plasma-panel"
            )
            kscreen_dropin = (
                build_root
                / "etc/systemd/user/plasma-kscreen.service.d/"
                "x86-64-setup-display-order.conf"
            ).read_text()
            plasmashell_dropin = (
                build_root
                / "etc/systemd/user/plasma-plasmashell.service.d/"
                "x86-64-setup-display-order.conf"
            ).read_text()
            service = (
                build_root
                / "etc/systemd/user/x86-64-setup-plasma-panel.service"
            ).read_text()
            wants_link = (
                build_root
                / "etc/systemd/user/graphical-session.target.wants/"
                "x86-64-setup-plasma-panel.service"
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
        self.assertIn('screenForConnector("${target_output}")', repair_script)
        self.assertIn('output.$target_output.priority.1', display_ready_script)
        self.assertIn("panel.screen = targetScreen;", repair_script)
        self.assertIn('panel.location = "bottom";', repair_script)
        self.assertIn("panel.floating = false;", repair_script)
        # It runs again when a screen is connected: a panel that KWin's script made
        # solid, for a maximized window, stays so.
        self.assertIn(
            'if (created || panel.opacity !== "opaque") {\n    panel.opacity = "translucent";\n}',
            repair_script,
        )
        self.assertIn("panel.length >= 100", repair_script)
        self.assertIn("systemctl --user restart plasma-plasmashell.service", repair_script)
        self.assertIn(
            "After=plasma-kscreen.service plasma-plasmashell.service",
            service,
        )
        self.assertIn("\nAfter=graphical-session.target\n", service)
        self.assertIn(
            "ExecStart=/usr/local/bin/x86-64-setup-plasma-panel", service
        )
        self.assertIn("TimeoutStartSec=150", service)
        self.assertEqual(wants_target, "../x86-64-setup-plasma-panel.service")
        self.assertFalse(legacy_link_remaining)
        self.assertIn("After=plasma-kwin_wayland.service", kscreen_dropin)
        self.assertIn(
            "After=plasma-kwin_wayland.service plasma-kscreen.service",
            plasmashell_dropin,
        )
        self.assertIn(
            "ExecStartPre=/usr/local/bin/x86-64-setup-plasma-display-ready",
            plasmashell_dropin,
        )

    def test_installs_plasma_panel_repair_for_deck(self) -> None:
        with fake_build() as build:
            build_root = build.root
            plasma_panel.setup_plasma_panel_repair("deck")

            display_ready_script = (
                build_root / "usr/local/bin/x86-64-setup-plasma-display-ready"
            )
            repair_script = build_root / "usr/local/bin/x86-64-setup-plasma-panel"
            self.assertTrue(display_ready_script.exists())
            self.assertTrue(repair_script.exists())
            self.assertIn('readonly target_output=""', repair_script.read_text())
            subprocess.run(["bash", "-n", str(display_ready_script)], check=True)
            subprocess.run(["bash", "-n", str(repair_script)], check=True)


if __name__ == "__main__":
    unittest.main()
