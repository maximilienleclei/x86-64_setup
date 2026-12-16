"""Nothing private may be tracked: this repository is public.

``.gitignore`` keeps such files out of ``git add``; this test also catches a
``git add -f`` (``python test.py`` runs before every commit). What is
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
    # Games: doc/rom_hack/ has patches and recipes only
    r"\.(nes|fds|sfc|smc|gb|gbc|gba|nds|3ds|cci|z64|n64|iso|ciso|wbfs|chd|nsp|xci|bps|ups|xdelta)$",
    r"^config/app/Digital Play Interface/data/",
    r"(^|/)sources\.tsv$",
    # The skill's private half has been here: it is in private/clean_torrents/ now
    r"^\.claude/skills/clean-torrents/(conventions\.md|reviewed-music\.txt|settings\.json|local\.md)$",
)
GAMES = ROOT / "config/app/Digital Play Interface/library/games.tsv"
SKILL = ROOT / ".claude/skills/clean-torrents"
# Where a game comes from: a link, a torrent's infohash, a store's ID
A_SOURCE = re.compile(r"https?://|magnet:|\b[0-9a-f]{40}\b|\bSteam \(|Proton Drive|Battle\.net", re.IGNORECASE)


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

    def test_the_game_list_says_nothing_of_where_games_come_from(self) -> None:
        header, *rows = GAMES.read_text(encoding="utf-8").splitlines()
        self.assertEqual(header.split("\t"), ["Follows", "Game", "System", "Platform", "Date"])
        for number, row in enumerate(rows, 2):
            with self.subTest(line=number):
                self.assertEqual(row.count("\t"), 4)
                self.assertNotRegex(row, A_SOURCE)

    def test_no_tracked_file_has_a_torrent_of_the_library(self) -> None:
        sources = GIT_COMMON_DIR.parent / "config/app/Digital Play Interface/data/sources.tsv"
        if not sources.is_file():
            self.skipTest("no sources.tsv here")
        infohash = re.compile(rb"\b[0-9a-f]{40}\b", re.IGNORECASE)
        ours = {found.lower() for found in infohash.findall(sources.read_bytes())}
        for path in _git("ls-files", "-z").split("\0"):
            if path and (ROOT / path).is_file():
                found = {match.lower() for match in infohash.findall((ROOT / path).read_bytes())}
                self.assertFalse(found & ours, f"{path} has the infohash of a game of sources.tsv")

    def test_the_skill_names_no_torrent(self) -> None:
        for path in SKILL.iterdir():
            if path.suffix in (".md", ".py", ".json"):
                with self.subTest(path=path.name):
                    self.assertNotRegex(path.read_text(encoding="utf-8"), r"magnet:|\b[0-9a-f]{40}\b")

    def test_the_public_patterns_catch_what_they_are_for(self) -> None:
        pattern = private_pattern()
        for path in ("private/notes.md", "private/tools/a/b.txt", "a/setup.EXE", "doc/rom_hack/Game.sfc", "game/x64/lib.dll",
                     "config/app/Digital Play Interface/data/launch.json",
                     "config/app/Digital Play Interface/library/sources.tsv",
                     ".claude/skills/clean-torrents/conventions.md"):
            with self.subTest(path=path):
                self.assertRegex(path, pattern)
        for path in ("config/app/Proton/setup.sh", "config/app/Proton/Proton.sh", "config/app/Digital Play Interface/play/exe_guess.py",
                     "doc/RECIPES.md", "doc/rom_hack/patch/dq1_original_design.ips", "config/app/Digital Play Interface/data_test.py",
                     "config/app/Digital Play Interface/library/games.tsv", ".claude/skills/clean-torrents/SKILL.md"):
            with self.subTest(path=path):
                self.assertNotRegex(path, pattern)
