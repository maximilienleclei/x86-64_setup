import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "config/app/lib/launcher_records.py"
spec = importlib.util.spec_from_file_location("launcher_records", SOURCE)
records = importlib.util.module_from_spec(spec)
spec.loader.exec_module(records)


def _epic_entry(folder: Path, written: str, version: str = "1") -> dict:
    return {"installationId": "ABC", "artifactId": "Fortnite", "complete": True, "dir": str(folder),
            "version": version, "writtenAt": written}


def _write_epic(path: Path, *entries: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    header = {"version": 1, "writtenAt": "2026-12-21T00:00:00Z", "entries": len(entries)}
    path.write_text("".join(json.dumps(line) + "\n" for line in [header, *entries]))


class EpicRecordsTests(unittest.TestCase):
    def test_a_game_installed_on_one_machine_is_ready_on_another(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp, "mnt/USB_SSD_900GB/Fortnite")
            game.mkdir(parents=True)
            desktop, legion = Path(tmp, "desktop/installations.jsonl"), Path(tmp, "legion/installations.jsonl")
            _write_epic(desktop, _epic_entry(game, "2026-12-21T02:57:19Z"), _epic_entry(game, "2026-12-21T03:07:00Z"))

            self.assertEqual(records.epic(desktop, [game]), ["Fortnite: this machine's record kept on its drive"])
            kept = json.loads((game.parent / ".x86-64-setup-launchers/epic/Fortnite/installation.json").read_text())
            self.assertEqual(kept["writtenAt"], "2026-12-21T03:07:00Z")  # Its last record

            self.assertEqual(records.epic(legion, [game]),
                             ["Fortnite: the drive's record taken (installed on another machine)"])
            header, entries = records._epic_lines(legion)
            self.assertEqual(header["entries"], 1)
            self.assertEqual(entries, [kept])
            self.assertEqual(records.epic(legion, [game]), [])  # The same: nothing to do

            # Updated on legion: its newer record goes to the drive, and from it to the desktop
            _write_epic(legion, kept, _epic_entry(game, "2026-12-23T10:00:00Z", "2"))
            records.epic(legion, [game])
            records.epic(desktop, [game])
            self.assertEqual(records._epic_latest(records._epic_lines(desktop)[1])["ABC"]["version"], "2")
            self.assertTrue(desktop.with_name("installations.jsonl.prev").exists())  # What it was, kept

    def test_a_game_in_the_folder_epic_makes_in_its_own(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp, "mnt/USB_SSD_900GB/Fall Guys")
            (game / "FallGuys").mkdir(parents=True)
            desktop, legion = Path(tmp, "desktop/installations.jsonl"), Path(tmp, "legion/installations.jsonl")
            _write_epic(desktop, _epic_entry(game / "FallGuys", "2026-12-23T01:31:49Z"))
            self.assertEqual(records.epic(desktop, [game]), ["Fall Guys: this machine's record kept on its drive"])
            self.assertEqual(records.epic(legion, [game]),
                             ["Fall Guys: the drive's record taken (installed on another machine)"])
            self.assertEqual(records._epic_lines(legion)[1][0]["dir"], str(game / "FallGuys"))

    def test_a_record_deeper_in_the_folder_is_not_its_game(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp, "mnt/USB_SSD_900GB/Fall Guys")
            game.mkdir(parents=True)
            desktop = Path(tmp, "desktop/installations.jsonl")
            _write_epic(desktop, _epic_entry(game / "a/FallGuys", "2026-12-23T01:31:49Z"))
            self.assertEqual(records.epic(desktop, [game]), [])

    def test_a_record_of_another_folder_is_never_taken(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp, "mnt/SSD/Control")
            kept = game.parent / ".x86-64-setup-launchers/epic/Control/installation.json"
            kept.parent.mkdir(parents=True)
            game.mkdir()
            kept.write_text(json.dumps(_epic_entry(Path("/elsewhere/Control"), "2026-12-21T00:00:00Z")))
            self.assertEqual(records.epic(Path(tmp, "installations.jsonl"), [game]), [])


class AnkamaRecordsTests(unittest.TestCase):
    def _release(self, repositories: Path, game: str, name: str, location, mtime: float | None = None) -> Path:
        folder = repositories / "production" / game / name
        (folder / "data").mkdir(parents=True)
        (folder / "release.json").write_text(json.dumps({"location": location, "version": "6.0"}))
        (folder / "data/icon.png").write_bytes(b"png")
        if mtime is not None:
            os.utime(folder / "release.json", (mtime, mtime))
        return folder

    def test_its_installed_release_goes_with_its_drive_letter_and_not_the_others(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp, "mnt/USB_SSD_900GB/Dofus Retro")
            game.mkdir(parents=True)
            legion, desktop = Path(tmp, "legion/repositories"), Path(tmp, "desktop/repositories")
            self._release(legion, "retro", "beta", False)  # Not installed
            self._release(legion, "retro", "main", "E:\\Retro", mtime=1000)
            self._release(desktop, "retro", "main", False)

            self.assertEqual(records.ankama(legion, {game: "e"}), ["Dofus Retro: this machine's record kept on its drive"])
            self.assertEqual(records.ankama(desktop, {game: "e"}),
                             ["Dofus Retro: the drive's record taken (installed on another machine)"])
            taken = json.loads((desktop / "production/retro/main/release.json").read_text())
            self.assertEqual(taken["location"], "E:\\Retro")
            self.assertTrue((desktop / "production/retro/main/data/icon.png").exists())
            self.assertFalse((desktop / "production/retro/beta").exists())
            self.assertEqual(records.ankama(desktop, {game: "e"}), [])  # The same now


if __name__ == "__main__":
    unittest.main()
