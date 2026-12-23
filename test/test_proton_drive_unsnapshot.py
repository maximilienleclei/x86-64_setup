"""Folders of Proton Drive out of the hourly snapshots (config/app/Proton Drive/system/unsnapshot.py, and
proton_drive_ready.py's ensure_own_subvolumes()). Not on btrfs here: a subvolume is a plain folder."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SYSTEM = Path(__file__).resolve().parents[1] / "config/app/Proton Drive/system"


def _load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, _SYSTEM / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


unsnapshot = _load("unsnapshot", "unsnapshot.py")
ready = _load("proton_drive_ready_unsnapshot", "proton_drive_ready.py")


def _put(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class PersistedTests(unittest.TestCase):
    def test_a_home_path_is_found_in_persist_through_its_bind_mount(self) -> None:
        mountinfo = (
            "30 1 0:55 /@ / rw - btrfs /dev/mapper/root rw\n"
            "31 30 0:55 /@persist /persist rw - btrfs /dev/mapper/root rw\n"
            "40 30 0:55 /@persist/home/max/cloud/Proton\\040Drive/consume /home/max/consume rw - btrfs /dev/mapper/root rw\n"
        )
        self.assertEqual(
            unsnapshot.persisted(Path("/home/max/consume/play/digital/content"), mountinfo),
            Path("/persist/home/max/cloud/Proton Drive/consume/play/digital/content"),
        )


class UnsnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.real = root / "persist/consume/play/digital/content"
        self.aside = root / "persist/.unsnapshot-old/consume/play/digital/content"
        _put(self.real / "19851120 Windows/Game/game.exe", b"exe")
        _put(self.real / "20041121 Nintendo DS/Rom.nds", b"rom")
        os.symlink("game.exe", self.real / "19851120 Windows/Game/link")
        self.subvolumes = set()
        for name, value in (("create_subvolume", lambda p: (p.mkdir(), self.subvolumes.add(p))),
                            ("is_subvolume", lambda p: p in self.subvolumes and p.is_dir()),
                            ("open_under", lambda p: []),
                            ("copy_tree", lambda s, d: unsnapshot.subprocess.run(["cp", "-a", f"{s}/.", f"{d}/"],
                                                                                 check=True))):  # (Not btrfs here)
            patcher = mock.patch.object(unsnapshot, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_folder_becomes_a_subvolume_with_everything_as_it_was(self) -> None:
        before = unsnapshot.listing(self.real)
        self.assertIn("out of the snapshots", unsnapshot.unsnapshot(self.real, self.real, self.aside))
        self.assertIn(self.real, self.subvolumes)
        self.assertEqual(unsnapshot.listing(self.real), before)  # Times, modes, links kept
        self.assertFalse(self.aside.exists())
        self.assertEqual(unsnapshot.unsnapshot(self.real, self.real, self.aside), "already out of the snapshots")

    def test_a_copy_that_differs_puts_the_old_folder_back(self) -> None:
        before = unsnapshot.listing(self.real)
        real_listing = unsnapshot.listing
        calls = []

        def listing(folder):
            calls.append(folder)
            found = real_listing(folder)
            return found if len(calls) == 1 else {**found, "extra": ("file", 1, 1, 0, None)}
        with mock.patch.object(unsnapshot, "listing", listing):
            with self.assertRaisesRegex(RuntimeError, "differs"):
                unsnapshot.unsnapshot(self.real, self.real, self.aside)
        self.assertEqual(real_listing(self.real), before)
        self.assertFalse(self.aside.exists())

    def test_a_folder_in_use_is_left(self) -> None:
        with mock.patch.object(unsnapshot, "open_under", lambda p: ["qbittorrent"]):
            with self.assertRaisesRegex(RuntimeError, "in use by qbittorrent"):
                unsnapshot.unsnapshot(self.real, self.real, self.aside)
        self.assertFalse(self.aside.exists())

    def test_an_interrupted_run_s_folder_goes_back(self) -> None:
        self.aside.parent.mkdir(parents=True)
        self.real.rename(self.aside)
        self.real.mkdir()  # The empty subvolume made before the copy
        self.subvolumes.add(self.real)
        self.assertIn("out of the snapshots", unsnapshot.unsnapshot(self.real, self.real, self.aside))
        self.assertEqual((self.real / "20041121 Nintendo DS/Rom.nds").read_bytes(), b"rom")

    def test_proton_drive_is_stopped_meanwhile_and_started_again(self) -> None:
        calls = []
        with mock.patch.object(unsnapshot, "client_active", lambda: True), \
                mock.patch.object(unsnapshot, "client", calls.append), \
                mock.patch.object(unsnapshot, "persisted", lambda p: self.real if p.name == "content" else self.real.parents[2]), \
                mock.patch.object(unsnapshot, "unsnapshot", lambda view, real, aside: "done"):
            self.assertEqual(unsnapshot.main(["consume/play/digital/content"]), 0)
        self.assertEqual(calls, ["stop", "start"])


    def test_a_copy_that_fails_puts_the_old_folder_back(self) -> None:
        before = unsnapshot.listing(self.real)

        def fail(source, dest):
            raise unsnapshot.subprocess.CalledProcessError(1, ["cp"])
        with mock.patch.object(unsnapshot, "copy_tree", fail):
            with self.assertRaises(unsnapshot.subprocess.CalledProcessError):
                unsnapshot.unsnapshot(self.real, self.real, self.aside)
        self.assertEqual(unsnapshot.listing(self.real), before)
        self.assertFalse(self.aside.exists())


class NewMachineTests(unittest.TestCase):
    def test_a_folder_not_there_yet_is_made_a_subvolume_one_there_is_left(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ready, "FOLDER", Path(tmp)):
            (Path(tmp) / "exist/plain").mkdir(parents=True)
            made = []
            self.assertEqual(ready.ensure_own_subvolumes(["consume/play/digital/content", "exist/plain"],
                                                         lambda p: (p.mkdir(), made.append(p))),
                             ["consume/play/digital/content"])
            self.assertEqual(made, [Path(tmp) / "consume/play/digital/content"])


if __name__ == "__main__":
    unittest.main()
