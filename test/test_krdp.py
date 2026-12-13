import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from config.hosts import HOSTS
from util.testing import fake_build

services = importlib.import_module("build.nb_setup_app_services")

_UNIT = "app-org.kde.krdpserver.service"
_ENTRY = "/usr/local/share/applications/x86-64-setup-remote-screen-{}.desktop"


class KrdpServerTests(unittest.TestCase):
    def setUp(self) -> None:
        secrets = tempfile.TemporaryDirectory()
        self.addCleanup(secrets.cleanup)
        self.password = Path(secrets.name) / "krdp_password"
        self.password.write_text("ab" * 24 + "\n")
        patcher = patch.object(services, "KRDP_PASSWORD", self.password)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_server_starts_with_the_session(self) -> None:
        with fake_build() as build:
            services.setup_krdp_server("max", "legion")

            link = build.path(f"/etc/systemd/user/plasma-workspace.target.wants/{_UNIT}")
            self.assertTrue(link.is_symlink())
            self.assertEqual(str(link.readlink()), f"/usr/lib/systemd/user/{_UNIT}")
            dropin = build.read(f"/etc/systemd/user/{_UNIT}.d/10-x86-64-setup.conf")
            self.assertIn("ExecStart=\nExecStart=/usr/local/bin/x86-64-setup-krdp-server\n", dropin)
            self.assertIn("Restart=on-failure\n", dropin)

    def test_server_listens_on_the_tailnet_with_the_shared_password(self) -> None:
        with fake_build() as build:
            services.setup_krdp_server("max", "legion")

            script = build.path("/usr/local/bin/x86-64-setup-krdp-server")
            self.assertTrue(script.stat().st_mode & 0o111)
            text = script.read_text()
            self.assertIn("dev tailscale0", text)
            self.assertIn('--address "$address"', text)
            self.assertIn("kde-authorized true remote-desktop org.kde.krdpserver", text)
            self.assertIn("--monitor 0", text)
            self.assertEqual(
                build.read("/etc/x86-64-setup/krdp_password"), self.password.read_text()
            )
            self.assertEqual(
                build.path("/etc/x86-64-setup/krdp_password").stat().st_mode & 0o777, 0o640
            )
            self.assertIn(
                "chown root:max /etc/x86-64-setup/krdp_password", build.chroot_commands
            )

    def test_certificate_is_the_persisted_one(self) -> None:
        with fake_build() as build:
            services.setup_krdp_server("max", "legion")

            commands = "\n".join(build.chroot_commands)
            self.assertIn(
                "--key Certificate /home/max/.local/share/krdpserver/krdp.crt", commands
            )
            self.assertIn(
                "--key CertificateKey /home/max/.local/share/krdpserver/krdp.key", commands
            )
            self.assertNotIn("SystemUserEnabled", commands)
            self.assertIn("--group General --key Quality 50", commands)

    def test_an_entry_for_each_other_machine(self) -> None:
        with fake_build() as build:
            services.setup_krdp_server("max", "legion")

            for host in HOSTS:
                entry = build.path(_ENTRY.format(host))
                if host == "legion":
                    self.assertFalse(entry.exists())
                else:
                    self.assertIn(
                        f"Exec=/usr/local/bin/x86-64-setup-remote-screen {host}\n",
                        entry.read_text(),
                    )

    def test_client_wakes_the_remote_screens_first(self) -> None:
        with fake_build() as build:
            services.setup_krdp_server("max", "legion")

            wake = build.path("/usr/local/bin/x86-64-setup-wake-screens")
            self.assertTrue(wake.stat().st_mode & 0o111)
            self.assertIn("--dpms on", wake.read_text())
            client = build.read("/usr/local/bin/x86-64-setup-remote-screen")
            self.assertLess(
                client.index('"$host" x86-64-setup-wake-screens'),
                client.index("exec sdl-freerdp3"),
            )

    def test_nothing_without_the_shared_password(self) -> None:
        self.password.unlink()
        with fake_build() as build:
            services.setup_krdp_server("max", "legion")

            self.assertFalse(
                build.path(f"/etc/systemd/user/plasma-workspace.target.wants/{_UNIT}").exists()
            )
            self.assertFalse(build.path("/etc/x86-64-setup/krdp_password").exists())


if __name__ == "__main__":
    unittest.main()
