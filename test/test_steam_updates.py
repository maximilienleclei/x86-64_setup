"""The Digital Play Interface's steam-updates service: on every machine, from the checkout, never on a schedule."""

import unittest
from pathlib import Path

from config.hosts import HOSTS
from test.test_build_smoke import _built_host
from util.shell import PROJECT_ROOT

UNIT = "x86-64-setup-steam-updates.service"


class SteamUpdatesTest(unittest.TestCase):
    def test_every_machine_runs_it_from_the_checkout_at_login(self) -> None:
        for host in HOSTS:
            with self.subTest(host=host), _built_host(host) as (build, _config):
                unit = build.read(f"/etc/systemd/user/{UNIT}")
                folder = unit.split("WorkingDirectory=")[1].splitlines()[0]
                module = unit.split("ExecStart=/usr/bin/python -m ")[1].splitlines()[0]
                relative = Path(folder).relative_to("/home/max/produce/x86-64_setup")
                self.assertTrue((PROJECT_ROOT / relative / (module.replace(".", "/") + ".py")).is_file())
                self.assertIn(f"ConditionPathIsDirectory={folder}/data", unit)  # (Its requests' folder)
                link = build.path(f"/etc/systemd/user/default.target.wants/{UNIT}")
                self.assertEqual(str(link.readlink()), f"../{UNIT}")
                self.assertFalse(build.path("/etc/systemd/user/x86-64-setup-steam-updates.timer").exists())


if __name__ == "__main__":
    unittest.main()
