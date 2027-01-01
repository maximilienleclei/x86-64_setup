"""Edition labels out of Waves's album and track titles (config/app/Waves/tidy_titles.py)."""

import importlib
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from util.testing import fake_build

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "config/app/Waves/tidy_titles.py"
wrapper_step = importlib.import_module("build.na_setup_app_wrappers")

_spec = importlib.util.spec_from_file_location("waves_tidy_titles", SCRIPT)
tidy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tidy)


def tree(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


class CleanTests(unittest.TestCase):
    def test_the_labels_go_whatever_their_form(self):
        for title, wanted in (
            ("Twenty Eight (Dolby Atmos)", "Twenty Eight"),
            ("Man On The Moon (Album Version (Explicit) / Dolby Atmos)", "Man On The Moon"),
            ("Man On The Moon (Album Version (Explicit) - Dolby Atmos)", "Man On The Moon"),
            ("T.G.I.F. (Album Version - Dolby Atmos)", "T.G.I.F."),
            ("Mr. Rager (Main - Dolby Atmos)", "Mr. Rager"),
            ("Maniac (Bonus Track)", "Maniac"),
            ("Ghost! (Acoustic Demo - Dolby Atmos)", "Ghost! (Acoustic Demo)"),
            ("Gone [Dolby Atmos]", "Gone"),
            ("Gone - Dolby Atmos", "Gone"),
            ("16. Soundtrack 2 My Life (dolby atmos)", "16. Soundtrack 2 My Life"),
            ("Girls (Explicit Version)", "Girls"),
            ("Afterwards (Bring Yo Friends) (Explicit Version)", "Afterwards (Bring Yo Friends)"),
            ("Man On The Moon · The End Of Day (Deluxe)", "Man On The Moon · The End Of Day"),
            ("Hybrid Theory (Deluxe Edition)", "Hybrid Theory"),
            ("Fighting Demons (Digital Deluxe)", "Fighting Demons"),
            ("Song (Explicit - Remastered)", "Song (Remastered)"),
            ("After Hours (Deluxe) [Explicit]", "After Hours"),
            ("Legends Never Die (5 Year Anniversary Edition)", "Legends Never Die"),
            ("Death Race For Love (Bonus Track Version)", "Death Race For Love"),
            ("Perdu d'avance (bonus version)", "Perdu d'avance"),
            ("Eyelid Movies (Expanded Edition)", "Eyelid Movies"),
            ("Civilisation édition ultime", "Civilisation"),
            ("Civilisation Édition Ultime", "Civilisation"),
            ("Civilisation (Édition ultime)", "Civilisation"),
            ("House Of Balloons (Original - MQA)", "House Of Balloons (Original)"),
            ("Thriller (25th Anniversary - Remastered)", "Thriller (Remastered)"),
        ):
            self.assertEqual(tidy.clean(title), wanted, title)

    def test_other_editions_and_titles_stay(self):
        for title in ("Come Over When You're Sober, Pt. 2 (og version)", "L'édition ultime de la vie",
                      "Ghost! (Rehearsal Demo)", "Self-Titled (Re-Recorded)", "Bonus - Round",
                      "Song (feat. Someone)", "Dog (Logo Version)", "Anthem (2011)", "Main Street", "The Main Event",
                      "House Of Balloons (Original)", "Atmosphere", "Explicit Content", "The Deluxe Life",
                      "Born For One Thing"):
            self.assertEqual(tidy.clean(title), title)
            self.assertFalse(tidy.labelled(title), title)


class LibraryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.library = Path(temporary.name)
        patch = mock.patch.object(tidy, "LIBRARY", self.library)
        patch.start()
        self.addCleanup(patch.stop)
        self.retagged = []
        patch = mock.patch.object(tidy, "retag", lambda track, field: self.retagged.append((track.name, field)))
        patch.start()
        self.addCleanup(patch.stop)

    def make(self, *names):
        for name in names:
            (self.library / name).parent.mkdir(parents=True, exist_ok=True)
            (self.library / name).write_bytes(b"")

    def test_only_the_tracks_named_so_are_retitled_and_renamed(self):
        self.make("The Weeknd/Trilogy/1-10. Twenty Eight (Dolby Atmos).m4a", "The Weeknd/Trilogy/2-07. Gone.m4a",
                  "The Weeknd/Trilogy/3-01. D.D. (Dolby Atmos).m4a", "The Weeknd/Trilogy/3-01. D.D..m4a",
                  "The Weeknd/Trilogy/cover (Dolby Atmos).jpg")
        self.assertEqual(tidy.main(), 0)
        self.assertEqual(sorted(self.retagged), [("1-10. Twenty Eight (Dolby Atmos).m4a", "title"),
                                                 ("3-01. D.D. (Dolby Atmos).m4a", "title")])
        self.assertEqual(tree(self.library), [
            "The Weeknd/Trilogy/1-10. Twenty Eight.m4a", "The Weeknd/Trilogy/2-07. Gone.m4a",
            "The Weeknd/Trilogy/3-01. D.D. (Dolby Atmos).m4a",  # Its name is taken: left alone
            "The Weeknd/Trilogy/3-01. D.D..m4a", "The Weeknd/Trilogy/cover (Dolby Atmos).jpg"])

    def test_a_labelled_album_is_renamed_or_joins_its_other_edition(self):
        self.make("Kid Cudi/Man On The Moon · The End Of Day (Deluxe)/01. In My Dreams.flac",
                  "Kid Cudi/Man On The Moon · The End Of Day (Deluxe)/cover.jpg",
                  "Kid Cudi/Indicud/01. Intro.m4a",
                  "The Weeknd/After Hours (Deluxe)/01. Alone Again.flac",
                  "The Weeknd/After Hours (Deluxe)/15. Nothing Compares.flac",
                  "The Weeknd/After Hours (Deluxe)/cover.jpg",
                  "The Weeknd/After Hours/01. Alone Again.m4a",
                  "The Weeknd/After Hours/01. Alone Again.flac",
                  "The Weeknd/After Hours/cover.jpg")
        (self.library / "The Weeknd/After Hours (Deluxe)/01. Alone Again.flac").write_bytes(b"deluxe")
        tidy.main()
        self.assertEqual(tree(self.library), [
            "Kid Cudi/Indicud/01. Intro.m4a",
            "Kid Cudi/Man On The Moon · The End Of Day/01. In My Dreams.flac",
            "Kid Cudi/Man On The Moon · The End Of Day/cover.jpg",
            "The Weeknd/After Hours (Deluxe)/01. Alone Again.flac",  # Taken there: stays
            "The Weeknd/After Hours/01. Alone Again.flac", "The Weeknd/After Hours/01. Alone Again.m4a",
            "The Weeknd/After Hours/15. Nothing Compares.flac", "The Weeknd/After Hours/cover.jpg"])
        self.assertIn(("01. In My Dreams.flac", "album"), self.retagged)
        self.assertNotIn(("01. Intro.m4a", "album"), self.retagged)

    def test_a_file_it_cannot_read_keeps_its_name_and_the_rest_go_on(self):
        self.make("a/b/1. One (Dolby Atmos).m4a", "a/b/2. Two (Dolby Atmos).m4a")

        def retag(track, field):
            if track.name.startswith("1."):
                raise ValueError("not an MP4")

        with mock.patch.object(tidy, "retag", retag), mock.patch("sys.stderr"):
            tidy.main()
        self.assertEqual(tree(self.library), ["a/b/1. One (Dolby Atmos).m4a", "a/b/2. Two.m4a"])


class InstallTests(unittest.TestCase):
    def test_it_is_installed_and_runs_once_waves_has_quit(self):
        with fake_build() as build:
            wrapper_step.install_app_wrappers()
            installed = build.path("/usr/local/lib/x86-64-setup/waves/tidy_titles.py")
            self.assertEqual(installed.read_text(), SCRIPT.read_text())
            self.assertTrue(installed.stat().st_mode & 0o111)
        launcher = (PROJECT_ROOT / "config/app/Waves/Waves.sh").read_text()
        self.assertLess(launcher.index('/opt/waves/Waves "$@" || status=$?'),
                        launcher.index("/usr/local/lib/x86-64-setup/waves/tidy_titles.py"))
        self.assertNotIn("exec bwrap", launcher)


if __name__ == "__main__":
    unittest.main()
