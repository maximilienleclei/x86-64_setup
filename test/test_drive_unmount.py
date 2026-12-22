import importlib
import unittest

from util.testing import fake_build

setup_storage = importlib.import_module("build.p_setup_storage")


class DriveUnmountTests(unittest.TestCase):
    def test_an_administrator_at_the_machine_unmounts_the_systems_drives(self) -> None:
        with fake_build() as build:
            setup_storage._configure_udisks2()

            rule = build.read("/etc/polkit-1/rules.d/50-x86-64-setup-drives.rules")
            self.assertIn('"org.freedesktop.udisks2.filesystem-unmount-others"', rule)
            self.assertIn('subject.isInGroup("wheel")', rule)
            self.assertIn("subject.local && subject.active", rule)
            self.assertNotIn("encrypted-unlock", rule)


if __name__ == "__main__":
    unittest.main()
