import importlib
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from util.testing import fake_build

prune = importlib.import_module("build.r_prune_caches")


def _output(text: str) -> SimpleNamespace:
    return SimpleNamespace(output=text, returncode=0)


class PatchedCachePruneTests(unittest.TestCase):
    def test_keeps_current_entry_and_newest_other(self) -> None:
        with fake_build() as build:
            root = build.path("/var/cache/pacman/pkg/arch-setup-patched/kwin")
            for age, key in enumerate(("newest", "second", "current", "oldest")):
                entry = root / key
                (entry / "previous").mkdir(parents=True)
                (entry / "package.pkg.tar").write_text(key)
                stamp = time.time() - 1000 * age
                os.utime(entry / "package.pkg.tar", (stamp, stamp))
                os.utime(entry, (stamp, stamp))
            (root / ".publish.abc").mkdir()
            state = build.path("/var/lib/arch-setup/kwin.state")
            state.parent.mkdir(parents=True)
            state.write_text("6.8.3-1.1|hash|6.8.3-1.2|current\n")

            prune._prune_patched_cache()

            self.assertEqual(
                sorted(path.name for path in root.iterdir()),
                ["current", "newest", "second"],
            )
            self.assertFalse((root / "newest/previous").exists())
            self.assertTrue((root / "newest/package.pkg.tar").exists())


class AurCheckoutPruneTests(unittest.TestCase):
    def test_old_aur_checkouts_go_and_the_build_caches_stay(self) -> None:
        with fake_build() as build:
            clone = build.path("/home/max/.cache/paru/clone")
            (clone / "cemu-bin/.git").mkdir(parents=True)
            (clone / "cemu-bin/cemu-bin-2.6-1-x86_64.pkg.tar.zst").write_text("old")
            (clone / "x86-64-setup-cemu/0123456789abcdef").mkdir(parents=True)
            (clone / "x86-64-setup-libretro-cores").mkdir()
            prune._prune_aur_checkouts("max")
            self.assertFalse((clone / "cemu-bin").exists())
            self.assertTrue((clone / "x86-64-setup-cemu/0123456789abcdef").is_dir())
            self.assertTrue((clone / "x86-64-setup-libretro-cores").is_dir())


class PacmanCachePruneTests(unittest.TestCase):
    def test_keeps_two_versions(self) -> None:
        with fake_build() as build:
            prune._prune_pacman_cache()
        self.assertIn("paccache --remove --keep 2", build.commands[-1])


class BestEffortTests(unittest.TestCase):
    def test_a_failed_prune_does_not_fail_the_build(self) -> None:
        with (
            patch.object(prune, "_prune_pacman_cache", side_effect=OSError("disk")),
            patch.object(prune, "_prune_patched_cache") as patched,
            patch.object(prune, "_prune_aur_checkouts") as aur,
            self.assertLogs(prune.logger, "WARNING"),
        ):
            prune.r_prune_caches("max")
        patched.assert_called_once_with()
        aur.assert_called_once_with("max")


if __name__ == "__main__":
    unittest.main()
