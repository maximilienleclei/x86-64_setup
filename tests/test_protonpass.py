import tomllib
import unittest
from pathlib import Path

class ProtonPassTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]

    def test_base_profile_installs_proton_pass_and_sandbox_runtime(self) -> None:
        with (self.project_root / "config/base.toml").open("rb") as stream:
            packages = tomllib.load(stream)["packages"]["extra"]

        self.assertIn("proton-pass-bin", packages)
        self.assertIn("bubblewrap", packages)

    def test_wrapper_isolates_the_official_package_home(self) -> None:
        wrapper = (self.project_root / "app/ProtonPass.sh").read_text()

        self.assertIn('proton_pass_home="/home/max/app/ProtonPass"', wrapper)
        self.assertIn('--ro-bind /opt/proton-pass /opt/proton-pass', wrapper)
        self.assertIn('--setenv HOME "$sandbox_home"', wrapper)
        self.assertIn('--bind "$proton_pass_home" "$sandbox_home"', wrapper)
        self.assertIn('--no-sandbox', wrapper)
        self.assertIn('--password-store=basic', wrapper)
        self.assertIn('--unshare-pid', wrapper)
        self.assertIn('--unshare-ipc', wrapper)
        self.assertIn('--unshare-uts', wrapper)
        self.assertIn('--unshare-cgroup', wrapper)
        self.assertIn('--cap-drop ALL', wrapper)
        self.assertNotIn('--ro-bind /home/max /home/max', wrapper)

    def test_vendor_desktop_entry_is_replaced_by_managed_wrapper(self) -> None:
        source = (self.project_root / "step/nf_cleanup_app_files.py").read_text()
        desktop = (
            self.project_root
            / "home_file/all/.local/share/applications/ProtonPass.desktop"
        ).read_text()

        self.assertIn('"proton-pass.desktop"', source)
        self.assertIn("Exec=/usr/local/bin/arch-setup-proton-pass %U", desktop)
        self.assertIn("Icon=proton-pass", desktop)

    def test_proton_pass_autostarts_from_the_common_home_files(self) -> None:
        autostart = (
            self.project_root / "home_file/all/.config/autostart/protonpass.desktop"
        ).read_text()

        self.assertIn("Type=Application", autostart)
        self.assertIn("Exec=/usr/local/bin/arch-setup-proton-pass", autostart)
        self.assertIn("X-KDE-autostart-phase=2", autostart)

    def test_proton_pass_home_is_created_with_other_persistent_app_homes(self) -> None:
        source = (self.project_root / "step/ne_setup_app_data.py").read_text()

        self.assertIn('"ProtonPass"', source)


if __name__ == "__main__":
    unittest.main()
