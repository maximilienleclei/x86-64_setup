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
    ALBUM = "/home/max/mnt/SATA_HDD_8000GB/listen#content/Some Artist/Some Album (2011)"
    NAMES = [
        "07. Plain Title.m4a",
        "1-01. Song (Remix) [Live].m4a",
        "03. Ghost! (Acoustic Demo - Live).m4a",
        "!Leading Bang.m4a",
        "#Leading Hash.m4a",
        "05. What's Up? * $money$ ^ | {x} \\ back + plus.m4a",
        "09. Café – été, naïve 🅴 ☆.m4a",
        "10. A.B.C..m4a",
        "11.  Two  Spaces.m4a",
    ]

    def test_each_pattern_hides_its_file_and_nothing_else(self):
        pairs = {name[:-4] + ".flac": name for name in self.NAMES}
        text = twins.ignore_text(pairs)
        for name in self.NAMES:
            self.assertTrue(ignored(text, f"{self.ALBUM}/{name}"), name)
            self.assertFalse(ignored(text, f"{self.ALBUM}/{name[:-4]}.flac"), name)
            self.assertFalse(ignored(text, f"{self.ALBUM}/x{name}"), name)
            self.assertFalse(ignored(text, f"{self.ALBUM}/{name}x"), name)
        self.assertFalse(ignored(text, f"{self.ALBUM}/2-01. Song (Remix) [Live].m4a"))
        self.assertFalse(ignored(text, f"{self.ALBUM}/cover.jpg"))
        self.assertFalse(ignored(text, f"{self.ALBUM}/"))  # The album's folder itself
        self.assertTrue(ignored(text, f"{self.ALBUM}/.ignore"))

    def test_the_patterns_hold_no_glob_or_regex_character(self):
        for name in self.NAMES:
            self.assertRegex(twins.pattern(name), r"^[A-Za-z0-9 ]*(\\u[0-9A-F]{4}[A-Za-z0-9 ]*)*$")

    def test_a_ignore_always_holds_a_pattern(self):
        # Without any, Jellyfin hides the whole folder
        self.assertIn("\n.ignore\n", twins.ignore_text({}))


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

    def test_the_ignore_is_written_rewritten_removed_and_someone_s_own_kept(self):
        folder = self.album("01. A.flac", "01. A.m4a", "02. B.flac")
        twins.main()
        written = (folder / ".ignore").read_text()
        self.assertEqual(written, twins.ignore_text({"01. A.flac": "01. A.m4a"}))
        mtime = (folder / ".ignore").stat().st_mtime_ns
        twins.main()
        self.assertEqual((folder / ".ignore").stat().st_mtime_ns, mtime)  # Unchanged: not rewritten
        (folder / "02. B.m4a").write_bytes(b"")
        twins.main()
        self.assertIn(twins.pattern("02. B.m4a"), (folder / ".ignore").read_text())
        for name in ("01. A.flac", "02. B.flac"):
            (folder / name).unlink()
        twins.main()
        self.assertFalse((folder / ".ignore").exists())
        own = self.album("01. A.flac", "01. A.m4a", album="Own")
        (own / ".ignore").write_text("*.flac\n")
        twins.main()
        self.assertEqual((own / ".ignore").read_text(), "*.flac\n")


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
