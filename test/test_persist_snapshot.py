"""The hourly snapshot of @persist (config/setup/persist_snapshot/): run against stand-ins for mount,
umount and btrfs, on a folder. The stand-in disk's free space grows by 10 GiB per snapshot deleted."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "config/setup/persist_snapshot/x86-64-setup-persist-snapshot"

FAKE_BTRFS = """#!/bin/bash
case "$1 $2" in
"subvolume snapshot") mkdir -p "$5" ;;
"subvolume delete") rm -r "$3"; echo $(( $(cat "$STATE/free") + 10 )) > "$STATE/free" ;;
"subvolume sync") ;;
"filesystem usage") echo "    Free (estimated):     $(( $(cat "$STATE/free") * 1024 * 1024 * 1024 ))  (min: 1)" ;;
*) exit 1 ;;
esac
"""


class PersistSnapshotTests(unittest.TestCase):
    def run_script(self, free_gib: int, existing: list[str]) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir, state, top = root / "bin", root / "state", root / "top"
            for folder in (bin_dir, state, top / "@persist"):
                folder.mkdir(parents=True)
            (state / "free").write_text(f"{free_gib}\n")
            for name, text in (("btrfs", FAKE_BTRFS), ("mount", "#!/bin/bash\n"), ("umount", "#!/bin/bash\n"),
                               ("rmdir", "#!/bin/bash\n")):
                (bin_dir / name).write_text(text)
                (bin_dir / name).chmod(0o755)
            for name in existing:
                (top / "@persist.snapshots" / name).mkdir(parents=True)
            env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "STATE": str(state),
                   "X86_64_SETUP_SNAPSHOT_TOP": str(top)}
            subprocess.run(["bash", str(SCRIPT)], env=env, check=True, capture_output=True)
            return sorted(p.name for p in (top / "@persist.snapshots").iterdir()) \
                if (top / "@persist.snapshots").exists() else []

    def recent(self, hours_ago: int) -> str:
        return subprocess.run(["date", "-d", f"-{hours_ago} hours", "+%Y-%m-%d_%H%M"],
                              capture_output=True, text=True, check=True).stdout.strip()

    def test_with_room_the_last_48_hours_stay(self) -> None:
        existing = [self.recent(3), self.recent(2), self.recent(1)]
        kept = self.run_script(free_gib=500, existing=existing)
        self.assertEqual(len(kept), 4)
        self.assertEqual(kept[:3], sorted(existing))

    def test_short_of_room_the_oldest_go_until_there_is_enough(self) -> None:
        existing = [self.recent(4), self.recent(3), self.recent(2), self.recent(1)]
        kept = self.run_script(free_gib=30, existing=existing)  # 2 deleted reach 50 GiB
        self.assertEqual(len(kept), 3)
        self.assertEqual(kept[:2], sorted(existing)[2:])

    def test_the_snapshot_just_taken_always_stays(self) -> None:
        existing = [self.recent(2), self.recent(1)]
        kept = self.run_script(free_gib=0, existing=existing)
        self.assertEqual(len(kept), 1)
        self.assertNotIn(kept[0], existing)


if __name__ == "__main__":
    unittest.main()
