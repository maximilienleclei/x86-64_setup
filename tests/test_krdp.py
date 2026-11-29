import importlib
import unittest

from util.testing import fake_build

services = importlib.import_module("step.nb_setup_app_services")

_UNIT = "app-org.kde.krdpserver.service"


class KrdpServerTests(unittest.TestCase):
    def test_server_starts_with_the_session(self) -> None:
        with fake_build() as build:
            services.setup_krdp_server("max")

            link = build.path(f"/etc/systemd/user/plasma-workspace.target.wants/{_UNIT}")
            self.assertTrue(link.is_symlink())
            self.assertEqual(str(link.readlink()), f"/usr/lib/systemd/user/{_UNIT}")

    def test_certificate_and_authorization_come_before_the_server(self) -> None:
        with fake_build() as build:
            services.setup_krdp_server("max")

            dropin = build.read(f"/etc/systemd/user/{_UNIT}.d/10-x86-64-setup.conf")
            self.assertIn("ExecStartPre=/usr/local/bin/x86-64-setup-krdp-prepare\n", dropin)
            script = build.path("/usr/local/bin/x86-64-setup-krdp-prepare")
            self.assertTrue(script.stat().st_mode & 0o111)
            self.assertIn("kde-authorized true remote-desktop org.kde.krdpserver", script.read_text())

    def test_login_password_and_persisted_certificate(self) -> None:
        with fake_build() as build:
            services.setup_krdp_server("max")

            commands = "\n".join(build.chroot_commands)
            self.assertIn("--key SystemUserEnabled true", commands)
            self.assertIn(
                "--key Certificate /home/max/.local/share/krdpserver/krdp.crt", commands
            )
            self.assertIn(
                "--key CertificateKey /home/max/.local/share/krdpserver/krdp.key", commands
            )


if __name__ == "__main__":
    unittest.main()
