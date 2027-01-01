"""The Dolby Atmos twins of the music library and the .ignore hiding them from Jellyfin (config/app/Waves/atmos_twins.py)."""

import importlib
import importlib.util
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from util.testing import fake_build

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "config/app/Waves/atmos_twins.py"
wrapper_step = importlib.import_module("build.na_setup_app_wrappers")

_spec = importlib.util.spec_from_file_location("waves_atmos_twins", SCRIPT)
twins = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(twins)

# The Ignore 0.2.1 library's pattern to regular expression (src/Ignore/IgnoreRule.cs, ReplacerStash.cs),
# which Jellyfin 12's .ignore rule uses: its replacers, in its order.
_REPLACERS = [
    (r"\\?\s+$", lambda m: " " if m.group(0).startswith("\\") else ""),  # TrailingSpaces
    (r"\\\s", lambda m: " "),  # EscapedSpaces
    (r"\.", lambda m: r"\."),  # LiteralDot
    (r"\+", lambda m: r"\+"),  # LiteralPlus
    (r"(?!\\)\?", lambda m: "[^/]"),  # QuestionMark
    (r"(^[^/]*$)", lambda m: "(^|/)" + m.group(1)),  # NoSlash
    (r"(?<!^)(?<!\*)\*(?!\*)", lambda m: "[^/]*"),  # NonLeadingSingleStar
    (r"^(?<!\*)\*(?!\*)", lambda m: ".*"),  # LeadingSingleStar
    (r"^(\*\*/|\*\*)", lambda m: ".*"),  # LeadingDoubleStar
    (r"(?<=/)\*\*/", lambda m: "(.*/)?"),  # MiddleDoubleStar
    (r"^\/", lambda m: "^"),  # LeadingSlash
    (r"\*\*$", lambda m: ".*$"),  # TrailingDoubleStar
    (r"\*\*", lambda m: "[^/]*"),  # OtherDoubleStar
    (r"^([^/\^]+/[^/]+)", lambda m: "^" + m.group(1)),  # MiddleSlash
    (r"^([^/]+)/$", lambda m: "(/|^)" + m.group(1) + "/"),  # TrailingSlash
    (r"([^/$]+)$", lambda m: m.group(1) + "(/.*)?$"),  # NoTrailingSlash
    (r"([^/$]+)$", lambda m: m.group(1) + "$"),  # Ending
]


def _utf16(text: str) -> str:
    """The text as .NET holds it: characters beyond the BMP as two surrogates."""
    data = text.encode("utf-16-be", "surrogatepass")
    return "".join(chr(data[i] << 8 | data[i + 1]) for i in range(0, len(data), 2))


def ignored(ignore_text: str, path: str) -> bool:
    """Whether Jellyfin hides path by this .ignore (DotIgnoreIgnoreRule, Ignore.IsPathIgnored)."""
    rules = []
    for line in [line.strip() for line in ignore_text.split("\n") if line.strip()]:
        if line.startswith("#"):
            continue
        negate = line.startswith("!")
        line = line[1:] if negate or line.startswith(("\\!", "\\#")) else line
        for expression, replace in _REPLACERS:
            line = re.sub(expression, replace, line)
        rules.append((negate, re.compile(line, re.IGNORECASE)))
    result = False
    for negate, rule in rules:
        if negate:
            result = result and not rule.search(_utf16(path))
        elif not result and rule.search(_utf16(path)):
            result = True
    return result


class PatternTests(unittest.TestCase):
    ROOT = "/home/max/mnt/SATA_HDD_8000GB/listen#content"
    TWINS = [
        ("Kid Cudi", "Man On The Moon · The End Of Day", "07. Plain Title.m4a"),
        ("Artist", "Album (2011) [Live]", "1-01. Song (Remix) [Live].m4a"),
        ("Artist", "Album (2011) [Live]", "03. Ghost! (Acoustic Demo - Live).m4a"),
        ("!Bang & #Hash", "$Money$ ^ | {x}", "!Leading Bang.m4a"),
        ("Artist", "Album", "05. What's Up? * $money$ ^ | {x} \\ back + plus.m4a"),
        ("Café", "été, naïve 🅴 ☆", "09. Café – été 🅴 ☆.m4a"),
        ("Artist", "A.B.C.", "10. A.B.C..m4a"),
        ("Artist", "Two  Spaces", "11.  Two  Spaces.m4a"),
    ]

    def test_each_pattern_hides_its_file_and_nothing_else(self):
        text = twins.ignore_text(self.TWINS)
        for artist, album, name in self.TWINS:
            folder = f"{self.ROOT}/{artist}/{album}"
            self.assertTrue(ignored(text, f"{folder}/{name}"), name)
            self.assertTrue(ignored(text, f"/home/max/consume/listen/content/{artist}/{album}/{name}"), name)
            for other in (f"{folder}/{name[:-4]}.flac", f"{folder}/x{name}", f"{folder}/{name}x",
                          f"{self.ROOT}/x{artist}/{album}/{name}", f"{self.ROOT}/{artist}/{album}x/{name}",
                          f"{self.ROOT}/{artist}/Other/{name}", f"{self.ROOT}/Other/{album}/{name}",
                          f"{folder}/cover.jpg", f"{folder}/", f"{self.ROOT}/{artist}/"):
                self.assertFalse(ignored(text, other), other)
        self.assertFalse(ignored(text, f"{self.ROOT}/Artist/Album (2011) [Live]/2-01. Song (Remix) [Live].m4a"))
        self.assertFalse(ignored(text, f"{self.ROOT}/Cudi/Man On The Moon · The End Of Day/07. Plain Title.m4a"))
        self.assertFalse(ignored(text, f"{self.ROOT}/"))  # The library itself
        self.assertTrue(ignored(text, f"{self.ROOT}/.ignore"))

    def test_the_patterns_hold_no_glob_or_regex_character_but_their_start(self):
        for twin in self.TWINS:
            self.assertRegex(twins.pattern(*twin), r"^\*\*//([A-Za-z0-9 ]|\\u[0-9A-F]{4}|/)*$")

    def test_a_ignore_always_holds_a_pattern(self):
        # Without any, Jellyfin hides the whole library
        self.assertEqual(twins.ignore_text([]), twins.HEADER + "\n.ignore\n")
        self.assertFalse(ignored(twins.ignore_text([]), f"{self.ROOT}/Artist/Album/01. Song.m4a"))


class TwinTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.library = Path(temporary.name)
        self.lengths = {}
        self.not_atmos = set()
        for name, fake in (("LIBRARY", self.library),
                           ("is_atmos", lambda track: track.name not in self.not_atmos),
                           ("length", lambda track: self.lengths.get(track.name, 100.0))):
            patch = mock.patch.object(twins, name, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def album(self, *names, artist="Artist", album="Album"):
        folder = self.library / artist / album
        folder.mkdir(parents=True, exist_ok=True)
        for name in names:
            (folder / name).write_bytes(b"")
        return folder

    def test_pairs_by_name_then_title_then_number_and_length(self):
        self.lengths = {"09. Moon Man (Original Score).flac": 200.0, "09. Moon Man.m4a": 201.0,
                        "12. Other.flac": 180.0, "12. Different.m4a": 240.0}
        folder = self.album(
            "01. Intro.flac", "01. Intro.m4a",  # Same name
            "17. T.G.I.F.flac", "17. T.G.I.F..m4a",  # Same title, Waves dropped the last dot
            "21. Out of Time (Remix).flac", "20. Out of Time (Remix).m4a",  # Renumbered
            "09. Moon Man (Original Score).flac", "09. Moon Man.m4a",  # Same number and length
            "12. Other.flac", "12. Different.m4a",  # Same number, another length: two tracks
            "30. Only Atmos.m4a", "31. Only Stereo.flac", "cover.jpg")
        self.assertEqual(twins.twins(folder), {
            "01. Intro.flac": "01. Intro.m4a",
            "09. Moon Man (Original Score).flac": "09. Moon Man.m4a",
            "17. T.G.I.F.flac": "17. T.G.I.F..m4a",
            "21. Out of Time (Remix).flac": "20. Out of Time (Remix).m4a",
        })

    def test_a_title_there_twice_pairs_only_by_name_and_aac_is_no_twin(self):
        self.lengths = {"2-01. Intro.m4a": 50.0}
        folder = self.album("1-01. Intro.flac", "1-01. Intro.m4a", "2-01. Intro.flac", "2-05. Intro.m4a",
                            "03. Song.flac", "03. Song.m4a")
        self.not_atmos = {"03. Song.m4a"}
        self.assertEqual(twins.twins(folder), {"1-01. Intro.flac": "1-01. Intro.m4a"})

    def test_the_library_s_ignore_is_written_rewritten_and_kept_with_no_twin(self):
        folder = self.album("01. A.flac", "01. A.m4a", "02. B.flac")
        old = self.album("01. C.flac", album="Old")
        (old / ".ignore").write_text(twins.OLD_HEADER + "\n.ignore\n")  # The first version's
        ignore = self.library / ".ignore"
        twins.main()
        self.assertEqual(ignore.read_text(), twins.ignore_text([("Artist", "Album", "01. A.m4a")]))
        self.assertFalse((old / ".ignore").exists())
        mtime = ignore.stat().st_mtime_ns
        twins.main()
        self.assertEqual(ignore.stat().st_mtime_ns, mtime)  # Unchanged: not rewritten
        (folder / "02. B.m4a").write_bytes(b"")
        twins.main()
        self.assertIn(twins.pattern("Artist", "Album", "02. B.m4a"), ignore.read_text())
        for name in ("01. A.flac", "02. B.flac"):
            (folder / name).unlink()
        twins.main()
        self.assertEqual(ignore.read_text(), twins.ignore_text([]))  # Still there: Jellyfin keeps reading it

    def test_someone_s_own_ignore_is_left_alone(self):
        self.album("01. A.flac", "01. A.m4a")
        (self.library / ".ignore").write_text("*.flac\n")
        with mock.patch("sys.stderr"):
            twins.main()
        self.assertEqual((self.library / ".ignore").read_text(), "*.flac\n")


class InstallTests(unittest.TestCase):
    def test_it_is_installed_and_runs_once_waves_has_quit_after_the_titles(self):
        with fake_build() as build:
            wrapper_step.install_app_wrappers()
            installed = build.path("/usr/local/lib/x86-64-setup/waves/atmos_twins.py")
            self.assertEqual(installed.read_text(), SCRIPT.read_text())
            self.assertTrue(installed.stat().st_mode & 0o111)
        launcher = (PROJECT_ROOT / "config/app/Waves/Waves.sh").read_text()
        self.assertLess(launcher.index("/usr/local/lib/x86-64-setup/waves/tidy_titles.py"),
                        launcher.index("/usr/local/lib/x86-64-setup/waves/atmos_twins.py"))


if __name__ == "__main__":
    unittest.main()
