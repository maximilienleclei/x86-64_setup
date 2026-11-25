import importlib
import unittest
from configparser import ConfigParser
from pathlib import Path
from unittest.mock import patch

from config.hosts import HOSTS
from config.loader import load_config
from util.testing import fake_build

app_services = importlib.import_module("step.nb_setup_app_services")
install_packages = importlib.import_module("step.h_install_packages")
proton_drive = importlib.import_module("step.hc_proton_drive")


class ProtonDriveTests(unittest.TestCase):
    def test_every_host_has_the_package_and_keeps_its_state(self) -> None:
        for host in HOSTS:
            with fake_build():
                config = load_config(host)
            with self.subTest(host=host):
                self.assertIn(proton_drive.PROTON_DRIVE_PACKAGE, config.packages.extra)
                for parent in (".cache", ".config", ".local/state"):
                    self.assertIn(
                        f"~/{parent}/proton-drive-linux", config.persisting_dirs
                    )

    def test_service_mounts_at_the_chosen_folder(self) -> None:
        with fake_build() as build:
            app_services.setup_proton_drive()

            dropin = build.read(
                "/etc/systemd/user/proton-drive.service.d/10-x86-64-setup.conf"
            )
            # An empty ExecStart= first, else the packaged one runs too.
            self.assertIn(
                'ExecStart=\nExecStart=/usr/bin/pdfs daemon "%h/cloud/Proton Drive"\n', dropin
            )
            ready = "x86-64-setup-proton-drive-ready.service"
            unit = build.read(f"/etc/systemd/user/{ready}")
            # No "wants" on the drive's services without its mount.
            self.assertIn("BindsTo=proton-drive.service", unit)
            # A dead mount passes for a mount point: a folder in it is looked at.
            self.assertIn('--mountpoint "$HOME/cloud/Proton Drive"', unit)
            self.assertIn('-d "$HOME/cloud/Proton Drive/consume"', unit)
            # Started by the drive's service itself: wanted by the target, it
            # would be in an ordering cycle and dropped.
            self.assertIn(f"[Unit]\nUpholds={ready}\n", dropin)
            self.assertNotIn("[Install]", unit)
            wants = build.path("/etc/systemd/user/graphical-session.target.wants")
            self.assertFalse((wants / ready).is_symlink())
            hook = build.path("/usr/local/lib/x86-64-setup/git-hooks/pre-push")
            self.assertEqual(hook.stat().st_mode & 0o777, 0o755)
            self.assertEqual(build.read("/etc/fuse.conf"), "user_allow_other\n")
            wait = build.path("/usr/local/bin/x86-64-setup-proton-drive-wait")
            self.assertEqual(wait.stat().st_mode & 0o777, 0o755)
            self.assertIn("ExecStartPre=-/usr/local/bin/x86-64-setup-proton-drive-wait\n", dropin)
            # "-": a folder that is mounted or not empty stays, without failing.
            for step in ("ExecStartPre", "ExecStopPost"):
                self.assertIn(f'{step}=-/usr/bin/rmdir "%h/cloud/Proton Drive"\n', dropin)
            link = build.path(
                "/etc/systemd/user/graphical-session.target.wants/proton-drive.service"
            )
            self.assertEqual(
                str(link.readlink()), "/usr/lib/systemd/user/proton-drive.service"
            )

    def _install(self, cached: bool) -> str:
        with fake_build() as build:
            archive = (
                "/home/max/.cache/paru/clone/x86-64-setup-proton-drive-for-linux/"
                f"proton-drive-for-linux-{proton_drive._pinned_version()}"
                "-x86_64.pkg.tar.zst"
            )
            if cached:
                build.path(archive).parent.mkdir(parents=True)
                build.path(archive).write_text("package")
            proton_drive.install_proton_drive("max")
            self.assertIn(f"pacman -U --noconfirm {archive}", build.chroot_commands)
            return "\n".join(map(str, build.commands))

    def test_compiles_only_when_not_cached(self) -> None:
        self.assertIn("makepkg", self._install(cached=False))
        self.assertNotIn("makepkg", self._install(cached=True))

    def test_never_installed_from_the_aur(self) -> None:
        with (
            fake_build(),
            patch.object(install_packages, "_paru_install") as paru,
            patch.object(install_packages, "install_proton_drive") as install,
            patch.object(install_packages, "_install_supported_protonvpn_stack"),
            patch.object(
                install_packages, "_install_qca_openssl_compatibility_package"
            ),
            patch.object(install_packages, "_install_patched_packages"),
        ):
            install_packages.h_install_packages(
                ["foo", proton_drive.PROTON_DRIVE_PACKAGE], "max"
            )
        paru.assert_called_once_with(["foo"], "max")
        install.assert_called_once_with("max")

    def test_secret_service_requests_start_kwallet(self) -> None:
        home = Path(__file__).parents[1] / "home_file/all"
        service = ConfigParser()
        service.optionxform = str
        service.read(home / ".local/share/dbus-1/services/org.freedesktop.secrets.service")
        section = service["D-BUS Service"]
        self.assertEqual(section["Name"], "org.freedesktop.secrets")
        # The unit systemd generates from this autostart entry.
        unit = section["SystemdService"]
        self.assertEqual(unit, "app-ksecretd@autostart.service")
        self.assertTrue((home / ".config/autostart/ksecretd.desktop").is_file())


if __name__ == "__main__":
    unittest.main()
