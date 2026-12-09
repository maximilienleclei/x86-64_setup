"""Nothing private may be tracked: this repository is public.

``.gitignore`` keeps such files out of ``git add``; this test also catches a
``git add -f`` (``python run_tests.py`` runs before every commit). What is
private: anything in ``private/``, the interface's personal data, Windows
binaries, and the paths listed in ``private/leak_guard/paths`` (one regular
expression per line, kept there so that the list itself stays private). Where
``private/`` exists, its leak guard must be installed (``private/README.md``).
"""

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True, text=True).stdout


# The main checkout's (private/ is untracked: a worktree has none)
GIT_COMMON_DIR = Path(_git("rev-parse", "--path-format=absolute", "--git-common-dir").strip())
LEAK_GUARD = GIT_COMMON_DIR.parent / "private/leak_guard"
PRIVATE_PATHS = LEAK_GUARD / "paths"

PUBLIC_PATTERNS = (
    r"(^|/)private/",
    r"\.(exe|dll)$",
    r"^config/app/Digital Play Interface/data/",
)


def private_pattern() -> re.Pattern[str]:
    patterns = list(PUBLIC_PATTERNS)
    if PRIVATE_PATHS.is_file():
        patterns += [line for line in PRIVATE_PATHS.read_text().splitlines() if line.strip() and not line.startswith("#")]
    return re.compile("|".join(f"(?:{pattern})" for pattern in patterns), re.IGNORECASE)


class PrivateFilesTests(unittest.TestCase):
    def test_no_private_file_is_tracked(self) -> None:
        tracked = _git("ls-files", "-z").split("\0")
        pattern = private_pattern()
        self.assertEqual([path for path in tracked if path and pattern.search(path)], [])

    def test_the_leak_guard_is_installed_where_private_exists(self) -> None:
        if not LEAK_GUARD.is_dir():
            self.skipTest("no private/ here")
        hook, guard = GIT_COMMON_DIR / "hooks/pre-push", LEAK_GUARD / "pre-push"
        if hook.is_symlink():
            self.assertEqual(hook.resolve(), guard.resolve())
        else:  # Proton Drive keeps no symlinks: a file that runs the guard
            self.assertIn(f'exec bash "{guard}" "$@"', hook.read_text().splitlines())
        self.assertEqual(Path(_git("config", "core.excludesFile").strip()).resolve(), (LEAK_GUARD / "gitignore").resolve())

    def test_the_public_patterns_catch_what_they_are_for(self) -> None:
        pattern = private_pattern()
        for path in ("private/notes.md", "private/tools/a/b.txt", "a/setup.EXE", "game/x64/lib.dll",
                     "config/app/Digital Play Interface/data/launch.json"):
            with self.subTest(path=path):
                self.assertRegex(path, pattern)
        for path in ("config/app/Proton/setup.sh", "config/app/Proton/Proton.sh", "config/app/Digital Play Interface/play/exe_guess.py",
                     "doc/RECIPES.md", "config/app/Digital Play Interface/data_test.py"):
            with self.subTest(path=path):
                self.assertNotRegex(path, pattern)
