import importlib
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


enable_services = importlib.import_module("build.i_enable_services")
setup_apps = importlib.import_module("build.nb_setup_app_services")


class CommunicationTailscaleTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]

    def test_tailscaled_is_enabled_on_all_supported_hosts(self) -> None:
        for hostname, should_enable in (
            ("desktop", True),
            ("macbook", True),
            ("deck", True),
            ("legion", True),
            ("unsupported", False),
        ):
            with TemporaryDirectory() as temporary:
                home = Path(temporary) / "home/max"
                with (
                    patch.object(enable_services, "chroot") as chroot,
                    patch.object(enable_services, "user_home", return_value=home),
                    patch.object(enable_services, "write_file"),
                ):
                    enable_services.i_enable_services("max", hostname)

                enabled = any(
                    call.args == ("systemctl enable tailscaled.service",)
                    for call in chroot.call_args_list
                )
                self.assertEqual(enabled, should_enable, hostname)

    def test_tailscale_state_is_persistent_from_the_base_profile(self) -> None:
        with (self.project_root / "config/base.toml").open("rb") as stream:
            base_config = tomllib.load(stream)

        self.assertIn("/var/lib/tailscale", base_config["persisting_dirs"])

        for hostname in ("desktop", "deck", "legion", "macbook"):
            with (self.project_root / f"config/host/{hostname}/{hostname}.toml").open("rb") as stream:
                host_config = tomllib.load(stream)

            self.assertNotIn(
                "/var/lib/tailscale", host_config.get("persisting_dirs", []), hostname
            )

    def test_tailscale_systray_is_installed_for_graphical_hosts(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "home/max"
            with (
                patch.object(
                    setup_apps,
                    "build_path",
                    side_effect=lambda path: root / path.lstrip("/"),
                ),
                patch.object(setup_apps, "user_home", return_value=home),
            ):
                setup_apps.install_tailscale_systray("max", "macbook")

            service_path = root / "etc/systemd/user/tailscale-systray.service"
            wrapper_path = root / "usr/local/bin/x86-64-setup-tailscale-systray"
            wants_path = root / (
                "etc/systemd/user/graphical-session.target.wants/"
                "tailscale-systray.service"
            )
            service = service_path.read_text()

            self.assertIn("ExecStartPre=/usr/bin/sudo -n /usr/bin/tailscale set --operator=%u", service)
            self.assertIn(
                "ExecStart=/usr/local/bin/x86-64-setup-tailscale-systray", service
            )
            self.assertIn("After=graphical-session.target dbus.service", service)
            self.assertIn("PartOf=graphical-session.target", service)
            self.assertIn(
                "Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%U/bus",
                service,
            )
            self.assertIn("Environment=XDG_RUNTIME_DIR=/run/user/%U", service)
            self.assertIn("Environment=XDG_CURRENT_DESKTOP=KDE", service)
            self.assertIn("WantedBy=graphical-session.target", service)
            self.assertIn("Restart=on-failure", service)
            self.assertTrue(wants_path.is_symlink())
            self.assertEqual(wants_path.readlink(), Path("../tailscale-systray.service"))
            self.assertTrue(wrapper_path.stat().st_mode & 0o111)
            redraw_path = root / "usr/local/bin/x86-64-setup-tailscale-systray-redraw"
            self.assertTrue(redraw_path.stat().st_mode & 0o111)
            self.assertIn(
                "ExecStartPost=-/usr/local/bin/x86-64-setup-tailscale-systray-redraw", service
            )
            self.assertFalse(
                (home / ".config/systemd/user/tailscale-systray.service").exists()
            )
            self.assertFalse(
                (home / ".config/systemd/user/default.target.wants/tailscale-systray.service").exists()
            )
            self.assertFalse(
                (home / ".config/autostart/tailscale-systray.desktop").exists()
            )

    def test_tailscale_systray_setup_is_removed_from_unsupported_builds(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "home/max"
            global_service_path = root / "etc/systemd/user/tailscale-systray.service"
            wrapper_path = root / "usr/local/bin/x86-64-setup-tailscale-systray"
            global_wants_path = root / (
                "etc/systemd/user/graphical-session.target.wants/"
                "tailscale-systray.service"
            )
            global_default_wants_path = root / (
                "etc/systemd/user/default.target.wants/tailscale-systray.service"
            )
            service_path = home / ".config/systemd/user/tailscale-systray.service"
            wants_path = home / (
                ".config/systemd/user/default.target.wants/tailscale-systray.service"
            )
            autostart_path = home / ".config/autostart/tailscale-systray.desktop"
            for path in (
                wrapper_path,
                global_service_path,
                global_wants_path,
                global_default_wants_path,
                service_path,
                wants_path,
                autostart_path,
            ):
                path.parent.mkdir(parents=True, exist_ok=True)
                if path in (global_wants_path, global_default_wants_path, wants_path):
                    path.symlink_to("../tailscale-systray.service")
                else:
                    path.write_text("legacy\n")

            with (
                patch.object(
                    setup_apps,
                    "build_path",
                    side_effect=lambda path: root / path.lstrip("/"),
                ),
                patch.object(setup_apps, "user_home", return_value=home),
            ):
                setup_apps.install_tailscale_systray("max", "unsupported")

            self.assertFalse(global_service_path.exists())
            self.assertFalse(wrapper_path.exists())
            self.assertFalse(global_wants_path.exists())
            self.assertFalse(global_default_wants_path.exists())
            self.assertFalse(service_path.exists())
            self.assertFalse(wants_path.exists())
            self.assertFalse(autostart_path.exists())


if __name__ == "__main__":
    unittest.main()
