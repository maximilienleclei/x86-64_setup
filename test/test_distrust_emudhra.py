import importlib
import os
import unittest

from util.testing import fake_build

j_configure_system = importlib.import_module("build.j_configure_system")


class DistrustEmudhraTests(unittest.TestCase):
    def test_its_authorities_go_to_the_blocklist_in_the_new_system(self) -> None:
        with fake_build() as build:
            j_configure_system._distrust_emudhra()

            script = "/usr/local/lib/x86-64-setup/distrust-emudhra"
            self.assertTrue(os.access(build.path(script), os.X_OK))
            self.assertEqual(build.chroot_commands, [script])
            text = build.read(script)
            self.assertIn("/etc/ca-certificates/trust-source/blocklist", text)
            self.assertIn("update-ca-trust extract", text)


if __name__ == "__main__":
    unittest.main()
