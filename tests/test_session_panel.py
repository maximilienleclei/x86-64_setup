import importlib
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


plasma_panel = importlib.import_module("step.oc_configure_plasma_panel")


class PlasmaPanelRepairTests(unittest.TestCase):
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
        self.assertIn('screenForConnector("${target_output}")', repair_script)
        self.assertIn('output.$target_output.priority.1', display_ready_script)
        self.assertIn("panel.screen = targetScreen;", repair_script)
        self.assertIn('panel.location = "bottom";', repair_script)
        self.assertIn("panel.floating = false;", repair_script)
        self.assertIn("panel.length >= 100", repair_script)
        self.assertIn("systemctl --user restart plasma-plasmashell.service", repair_script)
        self.assertIn(
            "After=plasma-kscreen.service plasma-plasmashell.service",
            service,
        )
        self.assertNotIn("After=graphical-session.target", service)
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


if __name__ == "__main__":
    unittest.main()
