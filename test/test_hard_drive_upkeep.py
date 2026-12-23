"""The hard drives' nightly upkeep (config/system/hard_drive_upkeep/hard_drive_upkeep.py)."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SCRIPT = Path(__file__).resolve().parents[1] / "config/system/hard_drive_upkeep/hard_drive_upkeep.py"
_spec = importlib.util.spec_from_file_location("hard_drive_upkeep", _SCRIPT)
upkeep = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(upkeep)


def _put(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class DrivesTests(unittest.TestCase):
    def test_the_ext4_mounts_under_mnt_on_a_spinning_disk(self) -> None:
        mounts = (
            "/dev/sdc1 /home/max/mnt/SATA_HDD_8000GB ext4 rw,relatime 0 0\n"
            "/dev/sdb1 /home/max/mnt/SATA_SSD_480GB btrfs rw 0 0\n"
            "/dev/sde1 /home/max/mnt/Some\\040SSD ext4 rw 0 0\n"
            "/dev/sdd1 /home/max/mnt/USB_HDD_2000GB ext4 rw 0 0\n"
            "/dev/sdf1 /media/elsewhere ext4 rw 0 0\n"
        )
        spinning = {"/dev/sdc1", "/dev/sdd1", "/dev/sdf1"}
        with mock.patch.object(upkeep, "_rotational", lambda device: device in spinning):
            self.assertEqual(
                upkeep.hard_drives(mounts),
                [Path("/home/max/mnt/SATA_HDD_8000GB"), Path("/home/max/mnt/USB_HDD_2000GB")],
            )

    def test_items_two_levels_below_content_folders_or_one_below_a_platform_drive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive = Path(tmp) / "hdd"
            _put(drive / "play#digital#content/19851120 Windows/Game/game.exe")
            _put(drive / "watch#content/Animated English Movie/Toy Story.mkv")
            _put(drive / "listen#content/Gojira/Fortitude/01.flac")
            _put(drive / "listen#content/Gojira/.hidden")
            _put(drive / "consume/consume/other")  # Not a content folder: its files only (step 1)
            self.assertEqual(
                [p.relative_to(drive).as_posix() for p in upkeep.items(drive)],
                ["listen#content/Gojira/Fortitude", "play#digital#content/19851120 Windows/Game",
                 "watch#content/Animated English Movie/Toy Story.mkv"],
            )
            usb = Path(tmp) / "usb"
            _put(usb / "consume#play#digital#content#19851120 Windows", b"")
            _put(usb / "Game/game.exe")
            _put(usb / ".abc.parts")
            self.assertEqual([p.name for p in upkeep.items(usb)], ["Game"])


class MeasureTests(unittest.TestCase):
    FILEFRAG = (
        "Filesystem type is: ef53\n"
        "File size of /d/a is 40960 (10 blocks of 4096 bytes)\n"
        " ext:     logical_offset:        physical_offset: length:   expected: flags:\n"
        "   0:        0..       3:       1000..      1003:      4:\n"
        "   1:        4..       9:       1004..      1009:      6:             last,eof\n"
        "/d/a: 1 extent found\n"
        "File size of /d/b is 8192 (2 blocks of 4096 bytes)\n"
        "   0:        0..       0:       5000..      5000:      1:\n"
        "   1:        1..       1:       9000..      9000:      1:       5001: last,eof\n"
        "/d/b: 2 extents found\n"
    )

    def test_contiguous_extents_are_one_piece(self) -> None:
        self.assertEqual(
            upkeep.parse_filefrag(self.FILEFRAG),
            {Path("/d/a"): [(1000, 1009)], Path("/d/b"): [(5000, 5000), (9000, 9000)]},
        )

    def test_a_piece_costs_a_jump(self) -> None:
        self.assertEqual(upkeep.file_slower(150_000_000, 1), 0.0)
        self.assertAlmostEqual(upkeep.file_slower(150_000_000, 3), 0.02)  # 2 jumps in 1 s of reading

    def test_jumps_between_files_far_apart(self) -> None:
        near, far = upkeep.JUMP_BLOCKS, upkeep.JUMP_BLOCKS + 1
        layout = [[(0, 9)], [(9 + near, 20 + near)], [(20 + near + far, 30 + near + far)], []]
        self.assertEqual(upkeep.jumps(layout), 1)

    def test_an_unchanged_item_isnt_measured_again(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            item = _put(Path(tmp) / "Game/a").parent
            state = Path(tmp) / "measured.json"
            with mock.patch.object(upkeep, "extents", lambda files: {f: [(0, 0)] for f in files}) as _:
                upkeep.Measured(state).get(item)
                measured = upkeep.Measured(state)
                measured.get(item)
                measured.save()
            with mock.patch.object(upkeep, "measure", side_effect=AssertionError("measured again")):
                upkeep.Measured(state).get(item)
                _put(item / "b")
                with self.assertRaises(AssertionError):
                    upkeep.Measured(state).get(item)


class RewriteTests(unittest.TestCase):
    def test_an_item_is_rewritten_in_place_the_same(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            item = Path(tmp) / "Game"
            _put(item / "game.exe", b"exe")
            _put(item / "data/level.dat", b"level" * 100)
            os.symlink("game.exe", item / "link")
            inode = (item / "game.exe").stat().st_ino
            self.assertEqual(upkeep.rewrite(item), "rewritten")
            self.assertEqual((item / "data/level.dat").read_bytes(), b"level" * 100)
            self.assertTrue((item / "link").is_symlink())
            self.assertNotEqual((item / "game.exe").stat().st_ino, inode)  # A new copy
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["Game"])  # Nothing hidden left

    def test_a_file_item_too(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            item = _put(Path(tmp) / "Toy Story.mkv", b"movie")
            self.assertEqual(upkeep.rewrite(item), "rewritten")
            self.assertEqual(item.read_bytes(), b"movie")
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["Toy Story.mkv"])

    def test_the_original_changed_meanwhile_is_left_as_it_is(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            item = Path(tmp) / "Game"
            _put(item / "a", b"1")
            real_run = upkeep.subprocess.run

            def run(cmd, **kwargs):
                result = real_run(cmd, **kwargs)
                _put(item / "b", b"2")  # Written to while it was copied
                return result
            with mock.patch.object(upkeep.subprocess, "run", run):
                self.assertEqual(upkeep.rewrite(item), "the original changed or was opened meanwhile")
            self.assertEqual(sorted(p.name for p in item.iterdir()), ["a", "b"])
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["Game"])

    def test_an_interrupted_run_is_finished_or_undone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive = Path(tmp)
            group = drive / "play#digital#content/19851120 Windows"
            _put(group / "Swapped/a")                       # The swap was done: the old copy goes
            _put(group / ".Swapped.upkeep-old/a")
            _put(group / ".Unswapped.upkeep-old/a", b"me")  # Renamed away, not back yet: put back
            _put(group / ".Copying.upkeep/Copying/a")        # Copy under way: goes
            _put(group / "Copying/a")
            done = upkeep.recover(drive)
            self.assertEqual(len(done), 3)
            self.assertEqual(sorted(p.name for p in group.iterdir()), ["Copying", "Swapped", "Unswapped"])
            self.assertEqual((group / "Unswapped/a").read_bytes(), b"me")


class RoomTests(unittest.TestCase):
    def test_a_rewrite_leaves_keep_free_of_the_drive(self) -> None:
        usage = mock.Mock(total=1000, free=200)
        with mock.patch.object(upkeep.shutil, "disk_usage", return_value=usage):
            self.assertTrue(upkeep.room(Path("/d"), 150))
            self.assertFalse(upkeep.room(Path("/d"), 151))


if __name__ == "__main__":
    unittest.main()
