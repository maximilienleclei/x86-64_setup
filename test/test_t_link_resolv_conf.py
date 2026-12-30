import importlib
import unittest

from util.testing import fake_build

step = importlib.import_module("build.t_link_resolv_conf")


class LinkResolvConfTests(unittest.TestCase):
    def test_the_build_machines_copy_becomes_a_link_to_the_stub_file(self) -> None:
        with fake_build() as build:
            copy = build.path("/etc/resolv.conf")
            copy.parent.mkdir(parents=True)
            copy.write_text("nameserver 127.0.0.53\n")
            step.t_link_resolv_conf()

            self.assertTrue(copy.is_symlink())
            self.assertEqual(str(copy.readlink()), "/run/systemd/resolve/stub-resolv.conf")
            self.assertEqual(build.commands, [])


if __name__ == "__main__":
    unittest.main()
