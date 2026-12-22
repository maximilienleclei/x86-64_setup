import importlib
import unittest

from util.testing import fake_build

j_configure_system = importlib.import_module("build.j_configure_system")


class HardwareClockTests(unittest.TestCase):
    def test_the_hardware_clock_keeps_local_time_as_windows_does(self) -> None:
        with fake_build() as build:
            j_configure_system._set_timezone()

            self.assertEqual(build.chroot_commands, ["hwclock --systohc --localtime"])


if __name__ == "__main__":
    unittest.main()
