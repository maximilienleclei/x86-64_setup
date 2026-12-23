"""config/app/lib/launcher_folders.sh: the publishers' launchers' game folders on the USB SSD, made at
start, those still empty removed at close."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LIBRARY = PROJECT_ROOT / "config/app/lib/launcher_folders.sh"
INSTALLED = "/usr/local/lib/x86-64-setup/launcher_folders.sh"
LAUNCHERS = ("Battle.net/Battle.net.sh", "Ankama Launcher/Ankama Launcher.sh",
             "Epic Games Launcher/Epic Games Launcher.sh")
BASH = shutil.which("bash")


def _run(drive: Path, script: str, plugged_in: bool = True) -> subprocess.CompletedProcess:
    """The library, its drive the given folder (plugged in: what mountpoint says), then script."""
    mountpoint = "mountpoint() { return 0; }" if plugged_in else "mountpoint() { return 1; }"
    code = f'source "{LIBRARY}"\nlauncher_folders_drive="{drive}"\n{mountpoint}\n{script}'
    return subprocess.run([BASH, "-euo", "pipefail", "-c", code], capture_output=True, text=True)


@unittest.skipUnless(BASH, "bash is required")
class LauncherFoldersTests(unittest.TestCase):
    def setUp(self) -> None:
        self.drive = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.drive)

    def test_each_games_folder_is_made_where_the_drive_is_plugged_in(self) -> None:
        result = _run(self.drive, 'f=(); launcher_folders_make f "StarCraft II" "Dofus 3.0"; printf "%s\\n" "${f[@]}"')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split("\n")[:2], [f"{self.drive}/StarCraft II", f"{self.drive}/Dofus 3.0"])
        self.assertTrue((self.drive / "StarCraft II").is_dir())

    def test_nothing_is_made_in_the_mount_point_of_a_drive_not_plugged_in(self) -> None:
        result = _run(self.drive, 'f=(); launcher_folders_make f "StarCraft II"; echo "${#f[@]}"', plugged_in=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "0")
        self.assertEqual(list(self.drive.iterdir()), [])

    def test_at_close_only_the_folders_without_a_file_go(self) -> None:
        (self.drive / "StarCraft II").mkdir()                      # Nothing installed
        (self.drive / "Dofus 3.0" / "Dofus-dofus3").mkdir(parents=True)  # The launcher's own folder, empty
        (self.drive / "Fall Guys" / "FallGuys" / "Empty").mkdir(parents=True)
        (self.drive / "Fall Guys" / "FallGuys" / "game.exe").touch()     # Installed: every folder stays
        (self.drive / "Fortnite").mkdir()                           # Not this launcher's
        folders = " ".join(f'"{self.drive}/{name}"' for name in ("StarCraft II", "Dofus 3.0", "Fall Guys"))
        result = _run(self.drive, f"launcher_folders_run {folders} -- bash -c 'exit 3'")
        self.assertEqual(result.returncode, 3, result.stderr)  # The launcher's status
        self.assertEqual(sorted(p.name for p in self.drive.iterdir()), ["Fall Guys", "Fortnite"])
        self.assertTrue((self.drive / "Fall Guys" / "FallGuys" / "Empty").is_dir())

    def test_the_launchers_load_the_installed_library(self) -> None:
        for launcher in LAUNCHERS:
            with self.subTest(launcher=launcher):
                text = (PROJECT_ROOT / "config/app" / launcher).read_text()
                self.assertIn(f"\nsource {INSTALLED}\n", text)
                self.assertIn("launcher_folders_make ", text)
                self.assertIn("launcher_folders_run ", text)


if __name__ == "__main__":
    unittest.main()
