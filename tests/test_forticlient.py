import importlib
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import call, patch


setup_apps = importlib.import_module("step.nb_setup_app_services")
enable_services = importlib.import_module("step.i_enable_services")


class FortiClientTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]
    supported_hosts = ("desktop", "macbook", "legion")

    def test_supported_profiles_install_forticlient_and_tray_runtime(self) -> None:
        for hostname in self.supported_hosts:
            config_path = self.project_root / f"config/host/{hostname}.toml"
            with config_path.open("rb") as stream:
                packages = tomllib.load(stream)["packages"]["extra"]

            self.assertIn("forticlient-vpn", packages, hostname)
            self.assertIn("gtk2", packages, hostname)

    def test_gui_wrapper_starts_tray_only_when_launched(self) -> None:
        wrapper = (self.project_root / "app/FortiClient.sh").read_text()

        self.assertIn("pgrep -u", wrapper)
        self.assertIn(
            "setsid bwrap \\\n        \"${sandbox_args[@]}\" \\\n        --",
            wrapper,
        )
        self.assertIn("/opt/forticlient/fortitray", wrapper)
        self.assertIn("systemd-run", wrapper)
        self.assertIn(
            'pkexec_bridge="/usr/local/bin/arch-setup-forticlient-pkexec"',
            wrapper,
        )
        self.assertIn("exec bwrap", wrapper)
        self.assertIn(
            "/opt/forticlient/gui/FortiClient \"$@\"",
            wrapper,
        )
        self.assertIn("--setenv DISPLAY \"$DISPLAY\"", wrapper)
        self.assertIn("--ro-bind /opt/forticlient /opt/forticlient", wrapper)
        self.assertIn(
            'forticlient_runtime_binds+=(--ro-bind "$path" "$path")',
            wrapper,
        )
        self.assertIn('forticlient_home="/home/max/app/FortiClientVPN"', wrapper)
        self.assertIn('legacy_app_home="/home/max/app/FortiClient"', wrapper)
        self.assertIn("for path in /run/forticlient", wrapper)
        self.assertIn("--dev-bind /dev/net/tun /dev/net/tun", wrapper)
        self.assertIn("--cap-drop ALL", wrapper)
        self.assertIn(
            "busctl --system --no-pager get-property org.freedesktop.systemd1",
            wrapper,
        )
        self.assertIn("ulimit -c 0", wrapper)
        self.assertIn("while :; do", wrapper)
        self.assertIn(
            'shutdown_marker="$forticlient_home/.forticlient-shutdown-requested"',
            wrapper,
        )
        self.assertIn(
            "[ -e /home/max/.forticlient-shutdown-requested ]",
            wrapper,
        )

    def test_pkexec_bridge_runs_vendor_actions_outside_the_sandbox(self) -> None:
        bridge = (self.project_root / "app/FortiClientPkexec.sh").read_text()

        self.assertIn("systemd-run", bridge)
        self.assertIn("/usr/bin/pkexec \"$@\"", bridge)
        self.assertIn("--on-active=3s", bridge)
        self.assertIn(
            "/usr/bin/pkexec \\\n        /usr/bin/systemd-run \\\n        --system",
            bridge,
        )
        self.assertIn("--no-block", bridge)
        self.assertIn("/usr/bin/killall fortitray", bridge)
        self.assertIn("exit 1", bridge)
        self.assertIn(
            "shutdown_marker=/home/max/.forticlient-shutdown-requested",
            bridge,
        )
        self.assertIn(': > "$shutdown_marker"', bridge)
        self.assertIn('rm -f "$shutdown_marker"', bridge)
        self.assertNotIn("systemctl --user --no-block stop", bridge)
        self.assertIn("busctl --system --no-pager get-property", bridge)
        self.assertIn("forticlient_2eservice", bridge)
        self.assertIn("printf 'SUDOPROMPT\\n'", bridge)
        self.assertNotIn('"$([', bridge)
        self.assertNotIn('])" =', bridge)
        self.assertIn(
            '[ "$2" = "/opt/forticlient/stop-forticlient.sh" ]',
            bridge,
        )

    def test_supported_install_writes_pkexec_bridge(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(
                setup_apps,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ):
                setup_apps._install_forticlient_wrapper("desktop")

            bridge_path = root / "usr/local/bin/arch-setup-forticlient-pkexec"
            self.assertEqual(
                bridge_path.read_text(),
                (self.project_root / "app/FortiClientPkexec.sh").read_text(),
            )
            self.assertTrue(bridge_path.stat().st_mode & 0o111)

    def test_unsupported_install_removes_pkexec_bridge(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bin_dir = root / "usr/local/bin"
            bin_dir.mkdir(parents=True)
            wrapper_path = bin_dir / "arch-setup-forticlient"
            bridge_path = bin_dir / "arch-setup-forticlient-pkexec"
            wrapper_path.write_text("old wrapper\n")
            bridge_path.write_text("old bridge\n")

            with patch.object(
                setup_apps,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ):
                setup_apps._install_forticlient_wrapper("deck")

            self.assertFalse(wrapper_path.exists())
            self.assertFalse(bridge_path.exists())

    def test_gui_desktop_entry_uses_manual_wrapper(self) -> None:
        desktop = (
            self.project_root
            / "home_file/all/.local/share/applications/forticlient.desktop"
        ).read_text()

        self.assertIn("Exec=/usr/local/bin/arch-setup-forticlient %U", desktop)
        self.assertIn("Icon=forticlient", desktop)

    def test_tray_autostart_removal_preserves_vendor_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            vendor_entry = root / "opt/forticlient/Fortitray.desktop"
            vendor_entry.parent.mkdir(parents=True)
            vendor_entry.write_text("vendor entry\n")
            autostart_entry = root / "etc/xdg/autostart/Fortitray.desktop"
            autostart_entry.parent.mkdir(parents=True)
            autostart_entry.symlink_to(vendor_entry)

            with patch.object(
                setup_apps,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ):
                setup_apps._disable_forticlient_autostart("desktop")

            self.assertFalse(autostart_entry.exists())
            self.assertFalse(autostart_entry.is_symlink())
            self.assertEqual(vendor_entry.read_text(), "vendor entry\n")

    def test_tray_autostart_is_untouched_on_unsupported_host(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            autostart_entry = root / "etc/xdg/autostart/Fortitray.desktop"
            autostart_entry.parent.mkdir(parents=True)
            autostart_entry.write_text("vendor entry\n")

            with patch.object(
                setup_apps,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ):
                setup_apps._disable_forticlient_autostart("deck")

            self.assertEqual(autostart_entry.read_text(), "vendor entry\n")

    def test_forticlient_scheduler_is_enabled_for_supported_host(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            with (
                patch.object(enable_services, "chroot") as chroot,
                patch.object(enable_services, "user_home", return_value=home),
                patch.object(enable_services, "write_file"),
            ):
                enable_services.i_enable_services("max", "legion")

            chroot.assert_any_call("systemctl enable forticlient.service")
            self.assertNotIn(
                call("systemctl disable forticlient.service"),
                chroot.call_args_list,
            )


if __name__ == "__main__":
    unittest.main()
