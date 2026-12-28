import importlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

subvolumes = importlib.import_module("build.b_create_mount_subvolumes")

MOUNTINFO = Path("/proc/self/mountinfo")
STORAGE_MOUNT = "98 30 0:31 /@storage /home/max/mnt/nvme0n1 rw,noatime - btrfs /dev/mapper/root rw\n"


class RetireStorageTests(unittest.TestCase):
    """@storage, the main disk's former ~/mnt/<main disk>, goes once it is empty and unmounted."""

    def _retire(self, mountinfo: str, *files: str) -> list[str]:
        real_read_text = Path.read_text

        def read_text(path: Path, *args, **kwargs) -> str:
            return mountinfo if path == MOUNTINFO else real_read_text(path, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "@storage/play/local").mkdir(parents=True)
            for name in files:
                (root / "@storage" / name).write_text("data")
            with mock.patch.object(Path, "read_text", read_text), \
                    mock.patch.object(subvolumes, "run_cmd") as run_cmd:
                subvolumes._retire_storage_subvolume(root)
            return [call.args[0] for call in run_cmd.call_args_list]

    def test_an_empty_unmounted_storage_is_deleted(self) -> None:
        self.assertEqual(len(self._retire("")), 1)
        self.assertIn("btrfs subvolume delete", self._retire("")[0])

    def test_a_storage_still_mounted_waits_for_a_later_update(self) -> None:
        self.assertEqual(self._retire(STORAGE_MOUNT), [])

    def test_a_storage_with_a_file_stays(self) -> None:
        self.assertEqual(self._retire("", "play/game.iso"), [])


if __name__ == "__main__":
    unittest.main()
