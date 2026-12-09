import importlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from util.shell import PROJECT_ROOT
from util.testing import fake_build

services = importlib.import_module("build.nb_setup_app_services")

SCRIPT = PROJECT_ROOT / "config/app/Jellyfin/jellyfin_update.sh"
TIMER = "x86-64-setup-jellyfin-update.timer"

# Stand-ins for podman and systemctl: they log their arguments and answer what
# the test put in their environment.
FAKE_PODMAN = """#!/usr/bin/bash
echo "podman $*" >> "$FAKE_LOG"
case "$1 $2" in
    "container inspect") [[ -n "$RUNNING" ]] || exit 125; echo "$RUNNING" ;;
    "pull --quiet") echo "$PULLED" ;;
esac
"""
FAKE_SYSTEMCTL = """#!/usr/bin/bash
echo "systemctl $*" >> "$FAKE_LOG"
"""


class UpdateScriptTests(unittest.TestCase):
    def _run(self, running: str, pulled: str = "") -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for name, text in (("podman", FAKE_PODMAN), ("systemctl", FAKE_SYSTEMCTL)):
                (folder / name).write_text(text)
                (folder / name).chmod(0o755)
            log = folder / "log"
            log.touch()
            env = {**os.environ, "PATH": f"{folder}:{os.environ['PATH']}",
                   "FAKE_LOG": str(log), "RUNNING": running, "PULLED": pulled}
            subprocess.run(["bash", str(SCRIPT)], check=True, env=env, capture_output=True)
            return log.read_text().splitlines()

    def test_a_new_image_restarts_jellyfin(self) -> None:
        calls = self._run("docker.io/jellyfin/jellyfin:latest " + "a" * 64, "b" * 64)
        self.assertIn("podman pull --quiet docker.io/jellyfin/jellyfin:latest", calls)
        self.assertIn("systemctl --user restart jellyfin.service", calls)

    def test_the_same_image_leaves_jellyfin_alone(self) -> None:
        calls = self._run("docker.io/jellyfin/jellyfin:latest " + "a" * 64, "a" * 64)
        self.assertIn("podman pull --quiet docker.io/jellyfin/jellyfin:latest", calls)
        self.assertFalse([call for call in calls if call.startswith("systemctl")])

    def test_nothing_happens_while_jellyfin_is_stopped(self) -> None:
        calls = self._run("")
        self.assertFalse([call for call in calls if "pull" in call or "restart" in call])


class UpdateInstallTests(unittest.TestCase):
    def test_the_daily_timer_is_enabled_for_the_user(self) -> None:
        with fake_build() as build:
            services.setup_jellyfin("max")
            units = build.home() / ".config/systemd/user"
            script = build.path("/usr/local/bin/x86-64-setup-jellyfin-update")
            self.assertEqual(script.read_text(), SCRIPT.read_text())
            self.assertEqual(script.stat().st_mode & 0o777, 0o755)
            link = units / "timers.target.wants" / TIMER
            self.assertEqual(str(link.readlink()), f"../{TIMER}")
            timer = (units / TIMER).read_text()
            self.assertIn("OnCalendar=*-*-* 04:30", timer)
            self.assertIn("Persistent=true", timer)
            self.assertIn("WantedBy=timers.target", timer)
            service = (units / "x86-64-setup-jellyfin-update.service").read_text()
            self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-jellyfin-update", service)


if __name__ == "__main__":
    unittest.main()
