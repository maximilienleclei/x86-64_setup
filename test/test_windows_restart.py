import importlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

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
            self.assertIn("Exec=/usr/local/bin/x86-64-setup-restart-into --ask windows", entry)
            icon = entry.split("Icon=", 1)[1].splitlines()[0]
            self.assertIn("<svg", build.read(icon))

    def test_both_commands_are_executable(self) -> None:
        with fake_build() as build:
            j_configure_system._install_windows_restart()

            for command in ("x86-64-setup-windows-boot", "x86-64-setup-restart-into"):
                self.assertTrue(os.access(build.path(f"/usr/local/bin/{command}"), os.X_OK), command)


class RestartIntoTests(unittest.TestCase):
    """x86-64-setup-restart-into, with every command it runs replaced: nothing restarts."""

    def _run(self, target: str, session: str = "exit 0", root: str = "exit 0") -> tuple[int, str, str]:
        script = Path("config/system/boot/x86-64-setup-restart-into").resolve()
        with tempfile.TemporaryDirectory() as folder:
            calls = Path(folder, "calls")
            for name, then in (("sudo", root), ("qdbus6", session), ("sleep", "exit 0"), ("zenity", "exit 1")):
                fake = Path(folder, name)
                fake.write_text(f'#!/bin/bash\necho "{name} ${{*//*\\/boot\\//}}" >> "{calls}"\n{then}\n')
                fake.chmod(0o755)
            done = subprocess.run(["bash", str(script), *target.split()], capture_output=True, text=True,
                                  env={**os.environ, "PATH": f"{folder}:{os.environ['PATH']}"})
            return done.returncode, done.stdout + done.stderr, calls.read_text() if calls.exists() else ""

    def test_a_restart_that_was_cancelled_leaves_nothing_armed(self) -> None:
        code, said, calls = self._run("windows")
        self.assertEqual((code, said), (0, "restarting\n"))
        self.assertRegex(calls, r"(?s)windows-boot next.*logoutAndReboot.*sleep 120.*windows-boot cancel")
        code, said, calls = self._run("eac")
        self.assertEqual((code, said), (0, "restarting\n"))
        self.assertRegex(calls, r"(?s)set-oneshot arch-eac.conf.*logoutAndReboot.*sleep 120.*set-oneshot \n")

    def test_the_session_does_not_close_when_the_other_system_cannot_start(self) -> None:
        code, said, calls = self._run("windows", root="echo no disk >&2; exit 1")
        self.assertEqual((code, said), (1, "Windows can't be started: no disk\n"))
        self.assertNotIn("logoutAndReboot", calls)

    def test_a_session_that_cannot_close_disarms_it(self) -> None:
        code, _, calls = self._run("windows", session="exit 1")
        self.assertEqual(code, 1)
        self.assertRegex(calls, r"windows-boot cancel\n$")

    def test_the_menu_asks_first(self) -> None:
        code, said, calls = self._run("--ask windows")
        self.assertEqual((code, said), (0, ""))
        self.assertNotIn("sudo", calls)


if __name__ == "__main__":
    unittest.main()
