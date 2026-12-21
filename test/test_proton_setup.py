import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from build import ne_setup_app_data as data
from build.he_upstream_packages import Release, Source
from util.testing import fake_build

SCRIPT = Path(__file__).resolve().parents[1] / "config/app/Proton/setup.sh"
INSTALLED = "/usr/local/lib/x86-64-setup-proton"


class ProtonSetupTests(unittest.TestCase):
    def _setup(self, release) -> list[str]:
        with patch.object(data, "copy_project_file") as copy, patch.object(data, "chroot_user") as chroot, \
                patch.object(data, "github_release", side_effect=release), \
                patch.object(data, "build_path", side_effect=lambda path: Path("/mnt/build") / path.lstrip("/")):
            data.setup_proton("max")
        self.copied = {call.args for call in copy.call_args_list}
        chroot.assert_called_once()
        return chroot.call_args.args

    def test_build_runs_the_script_as_the_user_with_the_newest_release(self) -> None:
        source = Source("https://example.org/GE-Proton11-19-x86_64.tar.gz", "ab" * 32)
        command = self._setup(lambda spec: Release("11.19", {"proton": source}, {}))
        self.assertEqual(command, (f"{INSTALLED}/setup.sh {source.url} {source.sha256}", "max"))
        self.assertEqual(self.copied, {
            (f"config/app/Proton/{name}", Path(f"/mnt/build{INSTALLED}") / name)
            for name in ("setup.sh", "drop_old_versions.py")})

    def test_the_project_out_of_reach_leaves_proton_as_it_is(self) -> None:
        for error in (OSError("offline"), LookupError("no asset")):
            with self.assertLogs(level="WARNING"):
                self.assertEqual(self._setup(error), (f"{INSTALLED}/setup.sh", "max"))

    def test_release_file(self) -> None:
        asset = tomllib.loads((SCRIPT.parent / "upstream.toml").read_text())["files"]["proton"]["asset"]
        names = ["GE-Proton11-19-aarch64.tar.gz", "GE-Proton11-19-x86_64.sha512sum", "GE-Proton11-19-x86_64.tar.gz"]
        self.assertEqual([n for n in names if re.search(asset, n)], names[2:])

    def test_app_home_belongs_to_the_user_on_a_new_machine(self) -> None:
        with fake_build() as build:
            data.create_app_directories("max")
            self.assertTrue((build.home() / "app/Proton").is_dir())
            self.assertIn("chown max:max /home/max/app/Proton", build.chroot_commands)

    def _run(self, home: Path, *args: str) -> subprocess.CompletedProcess:
        """setup.sh with its home and umu-run replaced."""
        folder = home.parent / "script"
        folder.mkdir(exist_ok=True)
        (folder / "setup.sh").write_text(SCRIPT.read_text().replace("/home/max/app/Proton", str(home)))
        shutil.copy(SCRIPT.with_name("drop_old_versions.py"), folder)
        (folder / "umu-run").write_text(f"#!/bin/sh\nmkdir -p '{home}/.local/share/umu/steamrt4'\necho umu $PROTONPATH\n")
        (folder / "umu-run").chmod(0o755)
        return subprocess.run(["bash", str(folder / "setup.sh"), *args], capture_output=True, text=True,
                              env={**os.environ, "PATH": f"{folder}:{os.environ['PATH']}"})

    def _build(self, home: Path, name: str) -> None:
        (home / "version" / name).mkdir(parents=True)
        (home / "version" / name / "proton").touch(mode=0o755)

    def test_installs_a_checked_build_and_keeps_what_games_need(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home, name = Path(tmp) / "Proton", "GE-Proton11-19-x86_64"
            for n in (2, 3, 4, 5, 9, 12):
                self._build(home, f"GE-Proton11-{n}-x86_64")
            (home / "games.json").write_text(json.dumps({
                "a": {"worked": ["GE-Proton11-3-x86_64"]}, "b": {"use": "GE-Proton11-4-x86_64"}}))
            info = home / "prefix/Never Played Since/config_info"
            info.parent.mkdir(parents=True)
            info.write_text("11.0-100\n/home/max/app/Proton/version/GE-Proton11-5-x86_64/files/lib/\n")
            archive = Path(tmp) / f"{name}.tar.gz"
            self._build(Path(tmp) / "new", name)
            with tarfile.open(archive, "w:gz") as tar:
                tar.add(Path(tmp) / "new/version" / name, name)
            wrong = self._run(home, archive.as_uri(), "0" * 64)
            self.assertEqual(wrong.returncode, 0, wrong.stderr)
            self.assertFalse((home / "version" / name).exists())  # Not what the project published
            self.assertIn("umu " + str(home / "version/GE-Proton11-12-x86_64"), wrong.stdout)
            done = self._run(home, archive.as_uri(), hashlib.sha256(archive.read_bytes()).hexdigest())
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("umu " + str(home / "version" / name), done.stdout)
            # 2 and 9: no game's; 12 and 19: the two newest
            self.assertEqual(sorted(p.name for p in (home / "version").iterdir()),
                             sorted(f"GE-Proton11-{n}-x86_64" for n in (3, 4, 5, 12, 19)))
            self.assertEqual([p.name for p in home.glob(".setup.*")], [])

    def test_an_older_build_asked_for_stays_and_gets_its_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home, name = Path(tmp) / "Proton", "GE-Proton9-20"
            for n in (12, 19):
                self._build(home, f"GE-Proton11-{n}-x86_64")
            self._build(Path(tmp) / "new", name)
            archive = Path(tmp) / f"{name}.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                tar.add(Path(tmp) / "new/version" / name, name)
            done = self._run(home, archive.as_uri(), hashlib.sha512(archive.read_bytes()).hexdigest())  # Its checksum then
            self.assertIn("umu " + str(home / "version" / name), done.stdout, done.stderr)
            self.assertEqual(len(list((home / "version").iterdir())), 3)

    def test_unreadable_choices_remove_nothing_and_no_build_at_all_stops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "Proton"
            self.assertNotEqual(self._run(home).returncode, 0)
            for n in range(1, 5):
                self._build(home, f"GE-Proton11-{n}-x86_64")
            for broken in ("{", "[]", '{"a": []}'):
                (home / "games.json").write_text(broken)
                self.assertEqual(self._run(home).returncode, 0)
                self.assertEqual(len(list((home / "version").iterdir())), 4)

    def test_fills_the_proton_sandbox_home(self) -> None:
        script = SCRIPT.read_text()
        self.assertIn('proton_home="/home/max/app/Proton"', script)
        # The same HOME and XDG folders as config/app/Proton/Proton.sh, so umu finds its runtime there
        for var, sub in (("DATA", ".local/share"), ("CONFIG", ".config"),
                         ("CACHE", ".cache"), ("STATE", ".local/state")):
            self.assertIn(f'XDG_{var}_HOME="$proton_home/{sub}"', script)
