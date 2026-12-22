"""Sober's launcher (config/app/Sober/Sober.sh), with a fake flatpak that only notes what it is asked."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "config/app/Sober/Sober.sh"
FLATPAK = """#!/bin/bash
echo "$*" >> "$FAKE/calls"
case "$*" in
  *" info "*) [ -e "$FAKE/installed" ] ;;
  *" install "*) [ ! -e "$FAKE/offline" ] && touch "$FAKE/installed" ;;
  *" update "*) [ ! -e "$FAKE/offline" ] ;;
esac
"""


class SoberTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.fake = Path(folder.name)
        for name, text in (("flatpak", FLATPAK), ("notify-send", "#!/bin/bash\n"),
                           ("mountpoint", '#!/bin/bash\n[ ! -e "$FAKE/unplugged" ]\n')):
            (self.fake / name).write_text(text)
            (self.fake / name).chmod(0o755)
        self.script = self.fake / "Sober.sh"
        self.script.write_text(SCRIPT.read_text().replace("/home/max/app/Sober", f"{self.fake}/home")
                               .replace("/home/max/mnt", f"{self.fake}/mnt"))

    def _run(self, *args: str) -> tuple[int, list[str]]:
        (self.fake / "calls").unlink(missing_ok=True)
        result = subprocess.run(
            ["bash", str(self.script), *args], capture_output=True, text=True,
            env={"PATH": f"{self.fake}:{os.environ['PATH']}", "FAKE": str(self.fake)})
        return result.returncode, (self.fake / "calls").read_text().splitlines()

    def test_installed_once_then_updated_once_a_day(self) -> None:
        code, calls = self._run()
        self.assertEqual(code, 0)
        self.assertTrue(any(" install " in call for call in calls))
        self.assertTrue(calls[-1].startswith("run "))
        _, calls = self._run()
        self.assertFalse(any(" install " in call or " update " in call for call in calls))
        os.utime(self.fake / "home/updated", (0, 0))
        _, calls = self._run()
        self.assertTrue(any(" update " in call for call in calls))

    def test_starts_without_network_once_installed(self) -> None:
        (self.fake / "offline").touch()
        self.assertEqual(self._run()[0], 1)
        (self.fake / "installed").touch()
        code, calls = self._run()
        self.assertEqual(code, 0)
        self.assertTrue(calls[-1].startswith("run "))

    def test_a_link_is_passed_on_and_no_file_or_real_bus_is(self) -> None:
        _, calls = self._run("roblox://example")
        run = calls[-1].split()
        self.assertEqual(run[-2:], ["org.vinegarhq.Sober", "roblox://example"])
        for refused in ("--nofilesystem=host:reset", "--nosocket=session-bus", "--nosocket=system-bus"):
            self.assertIn(refused, run)
        self.assertEqual([arg for arg in run if arg.startswith("--filesystem")],
                         [f"--filesystem={self.fake}/mnt/USB_SSD_900GB/Roblox"])
        self.assertNotIn("--sandbox", run)  # It would hide the app's own data: the login lost each time

    def test_the_game_is_on_the_usb_ssd_only(self) -> None:
        packages = self.fake / "home/.var/app/org.vinegarhq.Sober/data/sober/packages"
        packages.mkdir(parents=True)
        (packages / "old.apk").touch()
        self.assertEqual(self._run()[0], 0)
        self.assertEqual(packages.readlink(), self.fake / "mnt/USB_SSD_900GB/Roblox/packages")
        self.assertTrue(packages.is_dir())
        (self.fake / "unplugged").touch()
        code, calls = self._run()
        self.assertEqual(code, 1)
        self.assertFalse(any(call.startswith("run ") for call in calls))
