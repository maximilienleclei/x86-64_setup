import re
import unittest
from pathlib import Path
from unittest.mock import patch

from build import ne_setup_app_data as data
from util.testing import fake_build

SCRIPT = Path(__file__).resolve().parents[1] / "config/app/Proton/setup.sh"


class ProtonSetupTests(unittest.TestCase):
    def test_build_installs_the_script_and_runs_it_as_the_user(self) -> None:
        with patch.object(data, "copy_project_file") as copy, patch.object(data, "chroot_user") as chroot, \
                patch.object(data, "build_path", side_effect=lambda path: Path("/mnt/build") / path.lstrip("/")):
            data.setup_proton("max")
        copy.assert_called_once_with(
            "config/app/Proton/setup.sh", Path("/mnt/build/usr/local/lib/x86-64-setup-proton/setup.sh"), mode=0o755)
        chroot.assert_called_once_with("/usr/local/lib/x86-64-setup-proton/setup.sh", "max")

    def test_app_home_belongs_to_the_user_on_a_new_machine(self) -> None:
        with fake_build() as build:
            data.create_app_directories("max")
            self.assertTrue((build.home() / "app/Proton").is_dir())
            self.assertIn("chown max:max /home/max/app/Proton", build.chroot_commands)

    def test_every_download_is_pinned_with_a_checksum(self) -> None:
        script = SCRIPT.read_text()
        self.assertRegex(script, r'ge_sha512="[0-9a-f]{128}"')
        self.assertEqual(len(re.findall(r"^\s*download ", script, re.MULTILINE)), 1)
        self.assertIn('"${3}sum" --check', script)

    def test_fills_the_proton_sandbox_home(self) -> None:
        script = SCRIPT.read_text()
        self.assertIn('proton_home="/home/max/app/Proton"', script)
        # The same HOME and XDG folders as config/app/Proton/Proton.sh, so umu finds its runtime there
        for var, sub in (("DATA", ".local/share"), ("CONFIG", ".config"),
                         ("CACHE", ".cache"), ("STATE", ".local/state")):
            self.assertIn(f'XDG_{var}_HOME="$proton_home/{sub}"', script)
