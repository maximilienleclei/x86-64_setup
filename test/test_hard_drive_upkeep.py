"""The hard drives' nightly upkeep (config/system/hard_drive_upkeep/hard_drive_upkeep.py)."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test.fake_qbittorrent import FakeQBittorrent as FakeQBittorrentWeb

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


class MountedElsewhereTests(unittest.TestCase):
    MOUNTINFO = (
        "22 1 0:21 / / rw,relatime shared:1 - btrfs /dev/nvme0n1p2 rw\n"
        "80 22 8:33 / /home/max/mnt/SATA_HDD_8000GB rw,relatime shared:30 - ext4 /dev/sdc1 rw\n"
        "81 22 8:49 / /home/max/mnt/USB_HDD_2000GB rw shared:31 - ext4 /dev/sdd1 rw\n"
        "90 22 8:33 /listen#content /home/max/consume/listen/content rw shared:30 - ext4 /dev/sdc1 rw\n"
        "91 22 8:33 /watch#content/My\\040Show /home/max/elsewhere rw shared:30 - ext4 /dev/sdc1 rw\n"
        "92 22 0:21 /cloud /home/max/consume rw shared:1 - btrfs /dev/nvme0n1p2 rw\n"
    )

    def test_the_drives_folders_bind_mounted_elsewhere(self) -> None:
        hdd = Path("/home/max/mnt/SATA_HDD_8000GB")
        self.assertEqual(upkeep.mounted_elsewhere(hdd, self.MOUNTINFO),
                         [hdd / "listen#content", hdd / "watch#content/My Show"])
        self.assertEqual(upkeep.mounted_elsewhere(Path("/home/max/mnt/USB_HDD_2000GB"), self.MOUNTINFO), [])

    def test_their_items_are_never_rewritten_only_their_files_put_in_one_piece(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive = Path(tmp) / "hdd"
            _put(drive / "listen#content/Artist/Album/01.flac")
            _put(drive / "watch#content/Movies/Film/film.mkv")
            scattered = upkeep.Measure([1, 10**9, 0], 60.0, {"x": [10**9, 0.5]})

            class Measured:
                def get(self, item):
                    return scattered

                def save(self):
                    pass

            with mock.patch.object(upkeep, "mounted_elsewhere", lambda d: [drive / "listen#content"]), \
                    mock.patch.object(upkeep, "log"):
                files, items = upkeep.plan(drive, Measured(), None)
            self.assertEqual([item for _, item, _ in items], [drive / "watch#content/Movies/Film"])
            self.assertEqual(len(files), 2)  # Both items' files: put in one piece in place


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


    def test_an_item_is_worth_rewriting_past_10_s_and_5_percent_of_reading_it(self) -> None:
        def item(jumps_s, size):
            return upkeep.Measure([1, size, 0], jumps_s)
        self.assertTrue(upkeep.scattered_enough(item(264, 34_300_000_000)))       # Wreckfest: 115%
        self.assertFalse(upkeep.scattered_enough(item(32, 281_000_000_000)))      # Flight Simulator: 1.7%
        self.assertFalse(upkeep.scattered_enough(item(9, 100_000_000)))           # A few seconds: never

    def test_a_file_is_put_back_in_one_piece_past_5_percent(self) -> None:
        self.assertLess(upkeep.file_slower(1_500_000_000, 5), upkeep.FILE_SLOWER)    # 4 jumps in 10 s: 0.4%
        self.assertGreater(upkeep.file_slower(150_000_000, 7), upkeep.FILE_SLOWER)   # 6 jumps in 1 s: 6%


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
            real_run = upkeep.run_until

            def run(cmd, until):
                result = real_run(cmd, until)
                _put(item / "b", b"2")  # Written to while it was copied
                return result
            with mock.patch.object(upkeep, "run_until", run):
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
            _put(group / ".Copying.upkeep/Copying/a")        # Copy under way: kept, to go on with
            _put(group / "Copying/a")
            _put(group / ".Gone.upkeep/Gone/a")              # Its item gone: goes
            done = upkeep.recover(drive)
            self.assertEqual(len(done), 3)
            self.assertEqual(sorted(p.name for p in group.iterdir()),
                             [".Copying.upkeep", "Copying", "Swapped", "Unswapped"])
            self.assertEqual((group / "Unswapped/a").read_bytes(), b"me")

    def test_a_copy_stopped_at_until_is_kept_and_goes_on_the_next_night(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            item = Path(tmp) / "Game"
            _put(item / "a", b"1")
            _put(item / "b", b"2")

            def stopped(cmd, until):
                _put(Path(tmp) / ".Game.upkeep/Game/a", b"1")      # Part of it copied
                _put(Path(tmp) / ".Game.upkeep/Game/old", b"x")    # Since gone from the original
                return None
            with mock.patch.object(upkeep, "run_until", stopped):
                self.assertEqual(upkeep.rewrite(item, upkeep.datetime.datetime.now()), upkeep.PARTLY_COPIED)
            self.assertEqual(upkeep.copied(item), 2)
            self.assertEqual(sorted(p.name for p in item.iterdir()), ["a", "b"])  # The original as it was
            self.assertEqual(upkeep.rewrite(item), "rewritten")
            self.assertEqual(sorted(p.name for p in item.iterdir()), ["a", "b"])
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["Game"])

    def test_a_command_is_stopped_at_until(self) -> None:
        now = upkeep.datetime.datetime.now()
        start = upkeep.time.monotonic()
        self.assertIsNone(upkeep.run_until(["sleep", "30"], now + upkeep.datetime.timedelta(seconds=0.2)))
        self.assertLess(upkeep.time.monotonic() - start, 10)
        self.assertEqual(upkeep.run_until(["false"], None), 1)

    def test_a_copy_no_better_is_dropped_the_original_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            item = Path(tmp) / "Game"
            _put(item / "a", b"1")
            inode = (item / "a").stat().st_ino
            with mock.patch.object(upkeep, "measure", lambda path: upkeep.Measure([1, 1, 0], 80.0)):
                self.assertEqual(upkeep.rewrite(item, None, was=100.0), upkeep.UNIMPROVED)
            self.assertEqual((item / "a").stat().st_ino, inode)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["Game"])
            with mock.patch.object(upkeep, "measure", lambda path: upkeep.Measure([1, 1, 0], 3.0)):
                self.assertEqual(upkeep.rewrite(item, None, was=100.0), "rewritten (100 s of jumps, 3 s now)")
            self.assertNotEqual((item / "a").stat().st_ino, inode)

    def test_a_copy_is_written_with_the_allocator_packing_then_put_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ext4 = Path(tmp) / "ext4"
            _put(ext4 / "sdz1/mb_stream_req", b"16\n")
            _put(ext4 / "sdz1/mb_group_prealloc", b"512\n")
            item = _put(Path(tmp) / "drive/Game/a").parent
            seen = []

            def run(cmd, until):
                seen.append((cmd[0], (ext4 / "sdz1/mb_stream_req").read_text().strip()))
                (item.parent / ".Game.upkeep/Game").mkdir(parents=True)
                _put(item.parent / ".Game.upkeep/Game/a")
                return 0
            with mock.patch.object(upkeep, "EXT4", ext4), mock.patch.object(upkeep, "_disk_of", lambda p: "sdz1"), \
                    mock.patch.object(upkeep, "run_until", run):
                self.assertEqual(upkeep.rewrite(item), "rewritten")
            self.assertEqual(seen, [("taskset", "65536")])  # On one CPU, packed
            self.assertEqual((ext4 / "sdz1/mb_stream_req").read_text(), "16\n")
            self.assertEqual((ext4 / "sdz1/mb_group_prealloc").read_text(), "512\n")

    def test_an_allocator_a_crash_left_packed_is_put_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ext4 = Path(tmp) / "ext4"
            _put(ext4 / "sdz1/mb_stream_req", b"65536\n")
            _put(ext4 / "sdz1/mb_group_prealloc", b"32768\n")
            drive = Path(tmp) / "drive"
            drive.mkdir()
            with mock.patch.object(upkeep, "EXT4", ext4), mock.patch.object(upkeep, "_disk_of", lambda p: "sdz1"):
                self.assertEqual(len(upkeep.recover(drive)), 1)
                self.assertEqual(upkeep.recover(drive), [])
            self.assertEqual((ext4 / "sdz1/mb_stream_req").read_text(), "16\n")
            self.assertEqual((ext4 / "sdz1/mb_group_prealloc").read_text(), "512\n")

    def test_a_command_stopped_at_until_takes_the_processes_it_started_along(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pidfile = Path(tmp) / "pid"
            now = upkeep.datetime.datetime.now()
            self.assertIsNone(upkeep.run_until(["sh", "-c", f"sleep 30 & echo $! > {pidfile}; wait"],
                                               now + upkeep.datetime.timedelta(seconds=0.5)))
            stat = Path(f"/proc/{pidfile.read_text().strip()}/stat")
            self.assertTrue(not stat.exists() or stat.read_text().split(") ")[1].startswith("Z"))

    def test_a_copy_of_an_item_no_longer_scattered_goes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive = Path(tmp)
            group = drive / "play#digital#content/19851120 Windows"
            for name in ("Tidy", "Scattered", "Unmeasured"):
                _put(group / name / "a")
                _put(group / f".{name}.upkeep/{name}/a")
            measured = upkeep.Measured(drive / "state.json")
            measured.items[str(group / "Tidy")] = upkeep.Measure([1, 10**9, 0], 0.0)
            measured.items[str(group / "Scattered")] = upkeep.Measure([1, 10**9, 0], 100.0)
            self.assertEqual(len(upkeep.drop_copies(drive, measured)), 1)
            self.assertEqual(sorted(p.name for p in group.glob(".*")), [".Scattered.upkeep", ".Unmeasured.upkeep"])


class FakeQBittorrent:
    def __init__(self, holding=()):
        self._holding, self.calls = list(holding), []

    def holding(self, item):
        return list(self._holding)

    def stop(self, hashes):
        self.calls.append(("stop", hashes))

    def start(self, hashes):
        self.calls.append(("start", hashes))


class FailingStart(FakeQBittorrent):
    def start(self, hashes):
        raise OSError("HTTP Error 403: Forbidden")  # As HTTPError, an OSError


class WorkTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.drive = Path(self.tmp.name)
        group = self.drive / "play#digital#content/19851120 Windows"
        self.scattered = _put(group / "Scattered/a").parent
        self.other = _put(group / "Other/b").parent
        self.done = []
        for name, value in (("busy", lambda drive, seconds=10: 0.0), ("room", lambda drive, size: True),
                            ("in_use", lambda path: False)):
            patcher = mock.patch.object(upkeep, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.rewrite_result, self.defrag_result = "rewritten", True
        patcher = mock.patch.object(upkeep, "rewrite", lambda item, until=None, was=None:
                                    self.done.append(("rewrite", item)) or self.rewrite_result)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(upkeep, "defrag", lambda f, until=None: self.done.append(("defrag", f))
                                    or self.defrag_result)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def _work(self, client=None, stopped=None, scattered=None):
        files = [(0.5, self.scattered / "a", 1), (0.2, self.other / "b", 1), (0.1, self.other / "c", 1)]
        _put(self.other / "c")
        measured = upkeep.Measured(self.drive / "state.json")
        upkeep._work(self.drive, files, scattered or [(100.0, self.scattered, 1)], measured, None, client,
                     stopped or self.drive / "stopped.json")

    def test_a_copy_stopped_at_until_ends_the_night_its_torrents_started_again(self) -> None:
        self.rewrite_result = upkeep.PARTLY_COPIED
        client = FakeQBittorrent(["h1"])
        self._work(client, scattered=[(100.0, self.scattered, 1), (50.0, self.other, 1)])
        self.assertEqual(self.done, [("rewrite", self.scattered)])
        self.assertEqual(client.calls, [("stop", ["h1"]), ("start", ["h1"])])

    def test_an_item_a_copy_didnt_improve_is_left_until_it_changes(self) -> None:
        self.rewrite_result = upkeep.UNIMPROVED
        measured = upkeep.Measured(self.drive / "state.json")
        measured.items[str(self.scattered)] = upkeep.Measure(upkeep.signature(upkeep.files_of(self.scattered)), 100.0)
        upkeep._work(self.drive, [], [(100.0, self.scattered, 1)], measured, None, None, self.drive / "stopped.json")
        self.assertTrue(measured.items[str(self.scattered)].unimproved)
        measured.save()
        again = upkeep.Measured(self.drive / "state.json")
        with mock.patch.object(upkeep, "items", lambda drive: [self.scattered]), \
                mock.patch.object(upkeep, "mounted_elsewhere", lambda drive: []):
            self.assertEqual(upkeep.plan(self.drive, again, None)[1], [])
            _put(self.scattered / "new")  # Changed: measured again, tried again
            with mock.patch.object(upkeep, "measure", lambda item: upkeep.Measure([2, 2, 0], 100.0)):
                self.assertEqual(len(upkeep.plan(self.drive, again, None)[1]), 1)

    def test_a_copy_stopped_before_goes_on_first(self) -> None:
        _put(self.drive / "play#digital#content/19851120 Windows/.Other.upkeep/Other/b")
        self._work(scattered=[(100.0, self.scattered, 1), (50.0, self.other, 1)])
        self.assertEqual(self.done[:2], [("rewrite", self.other), ("rewrite", self.scattered)])

    def test_an_e4defrag_stopped_at_until_ends_the_night(self) -> None:
        self.defrag_result = None
        self._work()
        self.assertEqual(self.done, [("rewrite", self.scattered), ("defrag", self.other / "b")])

    def test_items_first_then_the_files_of_the_others(self) -> None:
        self._work()
        self.assertEqual(self.done, [("rewrite", self.scattered), ("defrag", self.other / "b"),
                                     ("defrag", self.other / "c")])

    def test_its_torrents_are_stopped_for_a_rewrite_and_started_again(self) -> None:
        client = FakeQBittorrent(["h1", "h2"])
        stopped = self.drive / "stopped.json"
        noted = []
        real_note = upkeep._note_stopped
        with mock.patch.object(upkeep, "_note_stopped", lambda path, hashes: noted.append(list(hashes))
                               or real_note(path, hashes)):
            self._work(client, stopped)
        self.assertEqual(client.calls, [("stop", ["h1", "h2"]), ("start", ["h1", "h2"])])
        self.assertEqual(noted, [["h1", "h2"], []])  # Noted while stopped, for a crash
        self.assertFalse(stopped.exists())

    def test_torrents_not_started_again_leave_the_rewrite_done_and_noted_for_the_next_run(self) -> None:
        stopped = self.drive / "stopped.json"
        forgotten = []
        with mock.patch.object(upkeep.Measured, "forget", lambda self, item: forgotten.append(item)):
            self._work(FailingStart(["h1"]), stopped)
        self.assertEqual(forgotten[0], self.scattered)  # Measured again next night: not rewritten again
        self.assertEqual(upkeep.json.loads(stopped.read_text()), ["h1"])  # Started by the next run
        self.assertIn(("defrag", self.other / "b"), self.done)  # The night goes on

    def test_an_interrupted_run_s_torrents_are_started_again(self) -> None:
        base = self.drive / "stopped_torrents"
        upkeep.stopped_file(Path("/m/SATA_HDD"), base).write_text('["h1"]')
        upkeep.stopped_file(Path("/m/USB_HDD"), base).write_text('["h2"]')
        client = FakeQBittorrent()
        self.assertEqual(upkeep.restart_stopped(client, base), ["h1", "h2"])  # Every drive's
        self.assertEqual(client.calls, [("start", ["h1"]), ("start", ["h2"])])
        self.assertEqual(list(self.drive.glob("stopped_torrents.*")), [])
        upkeep.stopped_file(Path("/m/SATA_HDD"), base).write_text('["h3"]')
        self.assertEqual(upkeep.restart_stopped(None, base), [])  # qBittorrent not running: later
        self.assertTrue(upkeep.stopped_file(Path("/m/SATA_HDD"), base).exists())

    def test_the_drives_are_worked_on_at_the_same_time_and_one_failing_spares_the_other(self) -> None:
        import threading
        both_in = threading.Barrier(2, timeout=5)  # Each waits for the other: only met if they run together
        done = []

        def plan(drive, measured, until):
            both_in.wait()
            if drive.name == "bad":
                raise OSError("unplugged")
            return [], []
        with mock.patch.object(upkeep, "hard_drives", lambda: [Path("/m/bad"), Path("/m/good")]), \
                mock.patch.object(upkeep, "plan", plan), \
                mock.patch.object(upkeep, "recover", lambda drive: []), \
                mock.patch.object(upkeep, "qbittorrent", lambda: None), \
                mock.patch.object(upkeep, "_work", lambda drive, *args: done.append(drive.name)):
            upkeep.run(False, None, self.drive / "measured.json")
        self.assertEqual(done, ["good"])

    def test_an_item_still_in_use_is_left_and_its_torrents_started_again(self) -> None:
        client = FakeQBittorrent(["h1"])
        with mock.patch.object(upkeep, "in_use", lambda path: True), \
                mock.patch.object(upkeep, "RELEASE_WAIT", 0):
            self._work(client)
        self.assertEqual(client.calls, [("stop", ["h1"]), ("start", ["h1"])])
        self.assertNotIn(("rewrite", self.scattered), self.done)

    def test_a_busy_drive_is_waited_for_not_skipped(self) -> None:
        looks = iter([0.9, 0.0])
        real_idle = upkeep.Idle
        with mock.patch.object(upkeep, "busy", lambda drive, seconds=10: next(looks, 0.0)), \
                mock.patch.object(upkeep.time, "sleep", lambda s: None), \
                mock.patch.object(upkeep, "Idle", lambda drive: real_idle(drive, every=0)):
            self._work()
        self.assertEqual(self.done, [("rewrite", self.scattered), ("defrag", self.other / "b"),
                                     ("defrag", self.other / "c")])


    def test_the_torrents_holding_an_item(self) -> None:
        item = Path("/m/play#digital#content/19851120 Windows/Game")
        torrents = [
            {"hash": "own", "state": "uploading", "content_path": str(item)},
            {"hash": "file", "state": "queuedUP", "content_path": str(item / "game.bin")},
            {"hash": "pack", "state": "stalledUP", "content_path": str(item.parent)},
            {"hash": "stopped", "state": "stoppedUP", "content_path": str(item)},
            {"hash": "other", "state": "uploading", "content_path": str(item.parent / "Game 2")},
        ]
        client = upkeep.QBittorrent.__new__(upkeep.QBittorrent)
        client.call = lambda route, **fields: upkeep.json.dumps(torrents)
        self.assertEqual(client.holding(item), ["own", "file", "pack"])


class QBittorrentLoginTests(unittest.TestCase):
    def test_a_login_qbittorrent_forgot_while_an_item_was_copied_is_made_again(self) -> None:
        with FakeQBittorrentWeb() as web, mock.patch.object(upkeep, "QBITTORRENT", web.url):
            client = upkeep.QBittorrent(web.password)
            web.forget_all()  # Others logged in meanwhile: this one is gone
            client.start(["h1"])
            self.assertEqual((web.logins, web.requests), (2, ["torrents/start"]))


class RoomTests(unittest.TestCase):
    def test_a_rewrite_leaves_keep_free_of_the_drive(self) -> None:
        usage = mock.Mock(total=1000, free=200)
        with mock.patch.object(upkeep.shutil, "disk_usage", return_value=usage):
            self.assertTrue(upkeep.room(Path("/d"), 150))
            self.assertFalse(upkeep.room(Path("/d"), 151))


if __name__ == "__main__":
    unittest.main()
