import importlib
import tomllib
import unittest
from pathlib import Path

from config.apps import app_home_names, vendor_desktop_files
from util.testing import fake_build


class ProtonPassTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]

    def test_base_profile_installs_proton_pass_and_sandbox_runtime(self) -> None:
        with (self.project_root / "config/base.toml").open("rb") as stream:
            packages = tomllib.load(stream)["packages"]["extra"]

        self.assertIn("proton-pass", packages)
        self.assertIn("bubblewrap", packages)

    def test_wrapper_isolates_the_official_package_home(self) -> None:
        wrapper = (self.project_root / "config/app/Proton Pass/Proton Pass.sh").read_text()

        self.assertIn('proton_pass_home="/home/max/app/Proton Pass"', wrapper)
        self.assertIn('--ro-bind /usr/share/proton-pass /usr/share/proton-pass', wrapper)
        self.assertIn('    "${environment_args[@]}" \\\n', wrapper)
        self.assertIn('--bind "$proton_pass_home" "$sandbox_home"', wrapper)
        self.assertIn('--no-sandbox', wrapper)
        self.assertIn('--password-store=basic', wrapper)
        # Isolation flags: sandbox_namespace_args in config/app/lib/sandbox.sh.
        self.assertIn('    "${namespace_args[@]}" \\\n', wrapper)
        self.assertNotIn('--ro-bind /home/max /home/max', wrapper)

    def test_vendor_desktop_entry_is_replaced_by_managed_wrapper(self) -> None:
        desktop = (
            self.project_root
            / "config/home/.local/share/applications/ProtonPass.desktop"
        ).read_text()

        self.assertIn("proton-pass.desktop", vendor_desktop_files())
        self.assertIn("Exec=/usr/local/bin/x86-64-setup-proton-pass %U", desktop)
        self.assertIn("Icon=proton-pass", desktop)

    def test_proton_pass_autostarts_from_the_common_home_files(self) -> None:
        autostart = (
            self.project_root / "config/home/.config/autostart/protonpass.desktop"
        ).read_text()

        self.assertIn("Type=Application", autostart)
        self.assertIn("Exec=/usr/local/bin/x86-64-setup-proton-pass", autostart)
        self.assertIn("X-KDE-autostart-phase=2", autostart)

    def test_proton_pass_home_is_created_with_other_persistent_app_homes(self) -> None:
        self.assertIn("Proton Pass", app_home_names())



class StartInTrayTests(unittest.TestCase):
    def test_login_starts_it_through_the_tray_helper(self) -> None:
        entry = Path(__file__).parents[1] / "config/home/.config/autostart/protonpass.desktop"
        self.assertIn("Exec=/usr/local/bin/x86-64-setup-proton-pass-tray\n", entry.read_text())

    def test_the_helper_and_its_kwin_script_are_installed(self) -> None:
        services = importlib.import_module("build.nb_setup_app_services")
        with fake_build() as build:
            services.setup_proton_pass_tray()

            helper = build.path("/usr/local/bin/x86-64-setup-proton-pass-tray")
            self.assertTrue(helper.stat().st_mode & 0o111)
            text = helper.read_text()
            self.assertIn("/usr/local/bin/x86-64-setup-proton-pass &", text)
            # After Proton VPN: its session doesn't resume while the VPN connects
            self.assertLess(text.index("vpn_connected && break"), text.index("x86-64-setup-proton-pass &"))
            # and after the network settles (Tailscale changes it after the VPN)
            self.assertLess(text.index("! server_answers"), text.index("x86-64-setup-proton-pass &"))
            script = build.read("/usr/local/lib/x86-64-setup/proton_pass_to_tray.js")
            self.assertIn('"proton-pass"', script)
            self.assertIn("closeWindow()", script)


if __name__ == "__main__":
    unittest.main()
