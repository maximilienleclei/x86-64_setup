"""config/setup/home_layout/home_layout.py: what a persisted home holds of an older layout, moved at boot."""

import importlib
import importlib.util
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from config.loader import load_config
from util.testing import fake_build

_SCRIPT = Path(__file__).resolve().parent.parent / "config/setup/home_layout/home_layout.py"
_spec = importlib.util.spec_from_file_location("home_layout", _SCRIPT)
home_layout = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(home_layout)
persistence = importlib.import_module("build.c_mount_persisting_dirs")


def _index(home: Path, paths: list[str]) -> None:
    index = home / home_layout.PROTON_DRIVE_INDEX
    index.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(index)) as db:
        db.execute("CREATE TABLE remote_nodes (uid TEXT PRIMARY KEY, relPath TEXT NOT NULL UNIQUE)")
        db.executemany("INSERT INTO remote_nodes VALUES (?, ?)", [(f"u{i}", p) for i, p in enumerate(paths)])
        db.commit()


def _put(path: Path, text: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _run(home: Path) -> str:
    out = io.StringIO()
    with redirect_stdout(out), patch("sys.argv", ["home-layout", str(home)]):
        home_layout.main()
    return out.getvalue()


class HomeLayoutTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.home = Path(self._temporary.name) / "persist/home/max"
        self.home.mkdir(parents=True)
        self.proton_drive = self.home / "cloud/Proton Drive"

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_kept_folders_stay_games_join_the_library_and_nothing_is_left_to_the_cleanup(self) -> None:
        home, drive = self.home, self.proton_drive
        _put(drive / "consume/play/digital/games.tsv", "games")
        (drive / "consume/play/digital/content/19851120 Windows").mkdir(parents=True)
        _put(drive / "produce/x86-64_setup/README.md", "readme")
        _put(drive / "consume#play#digital#content/19941203 PlayStation/Wipeout 3/w.cue", "a stale copy")
        _put(home / "cloud/Nextcloud/GOAL.md", "goal")
        _put(home / "cloud/.Trash-1000/files/deleted.txt", "in the trash")
        _put(home / "consume#play#digital#content/19851120 Windows/Overcooked/oc.exe", "here only")
        _put(home / "consume#play#digital#content/19851120 Windows/Half-Life/hl.exe", "also in the cloud")
        _index(home, ["consume/play/digital/content/19851120 Windows/Half-Life"])
        _put(home / home_layout.NEXTCLOUD_SETTINGS, "[Accounts]\n0\\Folders\\1\\localPath=/home/max/cloud/Nextcloud/\n")
        _put(home / home_layout.LUDUSAVI_SETTINGS,
             "backup:\n  path: /home/max/cloud/Proton Drive/consume/play/digital/app/Ludusavi\n")

        log = _run(home)

        # Proton Drive's and Nextcloud's folders are where they were (mounted at their new place)
        self.assertEqual((drive / "consume/play/digital/games.tsv").read_text(), "games")
        self.assertEqual((drive / "produce/x86-64_setup/README.md").read_text(), "readme")
        self.assertEqual((home / "cloud/Nextcloud/GOAL.md").read_text(), "goal")
        self.assertIn("/home/max/produce/artificial_sapience_research/",
                      (home / home_layout.NEXTCLOUD_SETTINGS).read_text())
        self.assertEqual((home / home_layout.LUDUSAVI_SETTINGS).read_text(),
                         "backup:\n  path: /home/max/consume/play/digital/app/Ludusavi\n")
        # This disk's game the cloud lacks joins the library; the one it has is kept aside, never mixed
        windows = drive / "consume/play/digital/content/19851120 Windows"
        self.assertEqual((windows / "Overcooked/oc.exe").read_text(), "here only")
        self.assertFalse((windows / "Half-Life").exists())
        leftovers = home / home_layout.LEFTOVERS
        self.assertEqual((leftovers / "consume#play#digital#content/19851120 Windows/Half-Life/hl.exe").read_text(),
                         "also in the cloud")
        # What nothing mounts any more is kept aside, never left to the cleanup
        self.assertEqual((leftovers / "cloud/.Trash-1000/files/deleted.txt").read_text(), "in the trash")
        self.assertTrue((leftovers / "cloud/Proton Drive/consume#play#digital#content").is_dir())
        self.assertEqual(sorted(p.name for p in (home / "cloud").iterdir()), ["Nextcloud", "Proton Drive"])
        self.assertEqual(sorted(p.name for p in drive.iterdir()), ["consume", "produce"])
        self.assertFalse((home / "consume#play#digital#content").exists())
        self.assertIn("Half-Life", log)
        # qBittorrent follows each game, at the paths the mounted home shows
        moves = [json.loads(note.read_text()) for note in sorted((home / home_layout.QBITTORRENT_MOVES).glob("*.json"))]
        self.assertEqual(moves, [
            {"src": "/home/max/consume#play#digital#content/19851120 Windows/Half-Life",
             "dest": "/home/max/app/home-layout-leftovers/consume#play#digital#content/19851120 Windows/Half-Life"},
            {"src": "/home/max/consume#play#digital#content/19851120 Windows/Overcooked",
             "dest": "/home/max/consume/play/digital/content/19851120 Windows/Overcooked"},
        ])

        self.assertEqual(_run(home), "")  # Once: then nothing is there to move

    def test_the_apps_links_into_proton_drive_follow_it_and_others_stay(self) -> None:
        home = self.home
        saves = home / "app/RetroArch/.config/retroarch/saves"
        saves.parent.mkdir(parents=True)
        saves.symlink_to("/home/max/cloud/Proton Drive/consume/play/digital/app/RetroArch/saves")
        states = home / "app/RetroArch/.config/retroarch/states"
        states.symlink_to("/home/max/consume/play/digital/app/RetroArch/states")  # Already where it goes
        _run(home)
        self.assertEqual(str(saves.readlink()), "/home/max/consume/play/digital/app/RetroArch/saves")
        self.assertEqual(str(states.readlink()), "/home/max/consume/play/digital/app/RetroArch/states")

    def test_its_links_are_the_builds(self) -> None:
        app_data = importlib.import_module("build.ne_setup_app_data")
        self.assertEqual(set(home_layout.LINKS), set(app_data.PROTON_DRIVE_LINKS))

    def test_games_wait_in_the_leftovers_when_the_cloud_is_unknown(self) -> None:
        home = self.home
        (self.proton_drive / "consume/play/digital/content").mkdir(parents=True)
        _put(home / "consume#play#digital#content/19941203 PlayStation/Game/game.cue")
        _run(home)
        self.assertTrue((home / home_layout.LEFTOVERS / "consume#play#digital#content/19941203 PlayStation/Game").is_dir())
        self.assertFalse((home / "consume#play#digital#content").exists())

    def test_its_names_are_the_configurations(self) -> None:
        with fake_build():
            config = load_config("desktop")
        self.assertEqual(list(home_layout.SYNC_ONLY), config.proton_drive_sync_only)
        moved = config.persisting_moved
        for name in home_layout.SYNC_ONLY:
            self.assertEqual(moved[f"~/{name}"], f"~/{home_layout.PROTON_DRIVE}/{name}")
        self.assertEqual(moved[f"~/{home_layout.NEXTCLOUD_SHOWN}"], f"~/{home_layout.NEXTCLOUD}")
        self.assertIn(f"{home_layout.LIBRARY}/*", config.proton_drive_frozen)
        self.assertIn(f"~/{home_layout.LEFTOVERS.split('/')[0]}", config.persisting_dirs)
        self.assertNotIn("~/cloud", config.persisting_dirs)  # Shown in the home no more
        self.assertNotIn("~/consume#play#digital#content", config.persisting_dirs)

    def test_the_boot_moves_it_before_cleaning_and_never_cleans_what_the_moved_folders_are_kept_in(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(persistence, "build_path", lambda path: Path(temporary) / path.lstrip("/")):
            moved = {"~/consume": "~/cloud/Proton Drive/consume", "~/produce": "~/cloud/Proton Drive/produce",
                     "~/produce/artificial_sapience_research": "~/cloud/Nextcloud"}
            persistence._generate_persist_mount_script(["~/app"], "max", moved)
            script = (Path(temporary) / "usr/local/bin/mount-persisting-dirs.sh").read_text()
        layout, cleanup = script.index(persistence.HOME_LAYOUT), script.index("cleanup_recursive \"$item\"")
        self.assertLess(layout, cleanup)
        self.assertIn(f"{persistence.HOME_LAYOUT} /persist/home/max || SKIP_CLEANUP=1", script)
        self.assertIn('if [[ -n "${SKIP_CLEANUP:-}" ]]; then', script)
        current = script.split("CURRENT_DIRS=(")[1].split(")")[0]
        for kept in ("/home/max/cloud/Proton Drive/consume", "/home/max/cloud/Nextcloud", "/home/max/app"):
            self.assertIn(f'"{kept}"', current)  # Kept: never cleaned
        self.assertNotIn('"/home/max/consume"', current)
        produce = script.index('mount --bind "/persist/home/max/cloud/Proton Drive/produce" "/home/max/produce"')
        nested = script.index('mount --bind "/persist/home/max/cloud/Nextcloud" "/home/max/produce/artificial_sapience_research"')
        self.assertLess(produce, nested)  # In order: the folder it is in first


if __name__ == "__main__":
    unittest.main()
