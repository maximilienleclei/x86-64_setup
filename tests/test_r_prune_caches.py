import importlib
import json
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from util.testing import fake_build

prune = importlib.import_module("step.r_prune_caches")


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
    def test_keeps_what_the_next_build_reuses(self) -> None:
        with fake_build() as build:
            checkout = build.path("/home/max/.cache/paru/clone/proton-ge-custom-bin")
            (checkout / ".git").mkdir(parents=True)
            (checkout / "src/extracted").mkdir(parents=True)
            (checkout / "vcs-mirror").mkdir()
            (checkout / ".SRCINFO").write_text(
                "pkgbase = proton-ge-custom-bin\n"
                "\tsource = GE-Proton10-2.tar.gz::https://example.org/v/GE-Proton10-2.tar.gz\n"
                "\tsource_x86_64 = https://example.org/extra.patch#sha=1\n"
                "\tinstall = proton.install\n"
            )
            files = {
                "PKGBUILD": True,  # tracked
                "README.md": True,  # tracked, not a source
                "proton.install": True,
                "GE-Proton10-2.tar.gz": True,  # current source
                "extra.patch": True,
                "GE-Proton10-1.tar.gz": False,  # source of an old version
                "proton-ge-custom-bin-1:10.2-1-x86_64.pkg.tar.zst": True,  # installed
                "proton-ge-custom-bin-1:10.2-1-x86_64.pkg.tar.zst.sig": True,
                "proton-ge-custom-bin-1:10.1-1-x86_64.pkg.tar.zst": False,  # old
                "proton-ge-custom-bin-1:10.0-1-x86_64.pkg.tar.zst": True,  # in state
                "build.log": False,
            }
            for name in files:
                (checkout / name).write_text(name)
            (checkout / "x86-64-setup-proton-ge-custom-bin.json").write_text(
                json.dumps({"archive": "proton-ge-custom-bin-1:10.0-1-x86_64.pkg.tar.zst"})
            )

            with (
                patch.object(prune, "chroot", return_value=_output("proton-ge-custom-bin 1:10.2-1\n")),
                patch.object(prune, "run_cmd", return_value=_output("PKGBUILD\nREADME.md\n.SRCINFO\n")),
            ):
                prune._prune_aur_checkouts("max")

            for name, kept in files.items():
                with self.subTest(name=name):
                    self.assertEqual((checkout / name).exists(), kept)
            self.assertTrue((checkout / "x86-64-setup-proton-ge-custom-bin.json").exists())
            self.assertTrue((checkout / "vcs-mirror").is_dir())
            self.assertFalse((checkout / "src").exists())

    def test_azahar_monthly_state_archives_are_kept(self) -> None:
        with fake_build() as build:
            checkout = build.path("/home/max/.cache/paru/clone/azahar-git")
            (checkout / ".git").mkdir(parents=True)
            (checkout / ".SRCINFO").write_text("pkgbase = azahar-git\n")
            archive = "azahar-git-2.0.r1-1-x86_64.pkg.tar.zst"
            (checkout / archive).write_text("archive")
            (checkout / "x86-64-setup-monthly.json").write_text(
                json.dumps({"checked_at": 0, "packages": {"azahar-git": archive}})
            )
            with (
                patch.object(prune, "chroot", return_value=_output("")),
                patch.object(prune, "run_cmd", return_value=_output("")),
            ):
                prune._prune_aur_checkouts("max")
            self.assertTrue((checkout / archive).exists())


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


class StateFileRenameTests(unittest.TestCase):
    def test_state_written_before_the_rename_is_still_a_hit(self) -> None:
        import importlib
        import tempfile
        from pathlib import Path
        for module, name in (("step.hb_aur_cache", "cemu-bin.json"), ("step.ha_azahar_cache", "monthly.json")):
            with self.subTest(module=module), tempfile.TemporaryDirectory() as directory:
                cache = Path(directory)
                (cache / f"arch-setup-{name}").write_text("{}")
                state = importlib.import_module(module)._renamed_state(cache, name)
                self.assertEqual(state, cache / f"x86-64-setup-{name}")
                self.assertEqual(state.read_text(), "{}")
                self.assertFalse((cache / f"arch-setup-{name}").exists())
