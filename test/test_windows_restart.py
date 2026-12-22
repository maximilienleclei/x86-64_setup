import importlib
import os
import unittest

from util.testing import fake_build

j_configure_system = importlib.import_module("build.j_configure_system")


class WindowsRestartTests(unittest.TestCase):
    def test_the_menu_entry_follows_disks_with_windows(self) -> None:
        with fake_build() as build:
            j_configure_system._install_windows_restart()

            rule = build.read("/etc/udev/rules.d/70-x86-64-setup-windows-disk.rules")
            self.assertIn('ACTION=="add|remove"', rule)
            self.assertIn("restart x86-64-setup-windows-menu.service", rule)
            service = build.read("/etc/systemd/system/x86-64-setup-windows-menu.service")
            self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-windows-boot menu", service)
            self.assertEqual(build.chroot_commands, ["systemctl enable x86-64-setup-windows-menu.service"])
            entry = build.read("/usr/local/share/x86-64-setup/restart-into-windows.desktop")
            self.assertIn("Exec=/usr/local/bin/x86-64-setup-restart-into-windows", entry)
            icon = entry.split("Icon=", 1)[1].splitlines()[0]
            self.assertIn("<svg", build.read(icon))

    def test_both_commands_are_executable(self) -> None:
        with fake_build() as build:
            j_configure_system._install_windows_restart()

            for command in ("x86-64-setup-windows-boot", "x86-64-setup-restart-into-windows"):
                self.assertTrue(os.access(build.path(f"/usr/local/bin/{command}"), os.X_OK), command)


if __name__ == "__main__":
    unittest.main()
