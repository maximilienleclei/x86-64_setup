"""Dolby Atmos out of Waves's track titles (config/app/Waves/atmos_titles.py)."""

import importlib
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from util.testing import fake_build

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "config/app/Waves/atmos_titles.py"
wrapper_step = importlib.import_module("build.na_setup_app_wrappers")

_spec = importlib.util.spec_from_file_location("waves_atmos_titles", SCRIPT)
atmos_titles = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(atmos_titles)


class AtmosTitlesTests(unittest.TestCase):
    def test_the_mark_goes_whatever_its_form(self):
        for title, wanted in (
            ("Twenty Eight (Dolby Atmos)", "Twenty Eight"),
            ("Man On The Moon (Album Version (Explicit) / Dolby Atmos)", "Man On The Moon (Album Version (Explicit))"),
            ("Man On The Moon (Album Version (Explicit) - Dolby Atmos)", "Man On The Moon (Album Version (Explicit))"),
            ("Gone [Dolby Atmos]", "Gone"),
            ("Gone - Dolby Atmos", "Gone"),
            ("16. Soundtrack 2 My Life (dolby atmos)", "16. Soundtrack 2 My Life"),
            ("Atmosphere", "Atmosphere"),
            ("Born For One Thing", "Born For One Thing"),
        ):
            self.assertEqual(atmos_titles.clean(title), wanted, title)

    def test_only_the_tracks_named_so_are_retitled_and_renamed(self):
        with tempfile.TemporaryDirectory() as temporary:
            library = Path(temporary)
            album = library / "The Weeknd/Trilogy"
            album.mkdir(parents=True)
            for name in ("1-10. Twenty Eight (Dolby Atmos).m4a", "2-07. Gone.m4a", "2-07. Gone.flac",
                         "3-01. D.D. (Dolby Atmos).m4a", "3-01. D.D..m4a", "cover (Dolby Atmos).jpg"):
                (album / name).write_bytes(b"")
            retitled = []
            with mock.patch.object(atmos_titles, "LIBRARY", library), \
                    mock.patch.object(atmos_titles, "retitle", lambda track: retitled.append(track.name)):
                self.assertEqual(atmos_titles.main(), 0)
            self.assertEqual(retitled, ["1-10. Twenty Eight (Dolby Atmos).m4a", "3-01. D.D. (Dolby Atmos).m4a"])
            self.assertEqual(sorted(p.name for p in album.iterdir()), [
                "1-10. Twenty Eight.m4a", "2-07. Gone.flac", "2-07. Gone.m4a",
                "3-01. D.D. (Dolby Atmos).m4a",  # Its name is taken: left alone
                "3-01. D.D..m4a", "cover (Dolby Atmos).jpg"])

    def test_a_file_it_cannot_read_keeps_its_name_and_the_rest_go_on(self):
        with tempfile.TemporaryDirectory() as temporary:
            library = Path(temporary)
            for name in ("a/1. One (Dolby Atmos).m4a", "a/2. Two (Dolby Atmos).m4a"):
                (library / name).parent.mkdir(exist_ok=True)
                (library / name).write_bytes(b"")
            def retitle(track):
                if track.name.startswith("1."):
                    raise ValueError("not an MP4")
            with mock.patch.object(atmos_titles, "LIBRARY", library), \
                    mock.patch.object(atmos_titles, "retitle", retitle), mock.patch("sys.stderr"):
                atmos_titles.main()
            self.assertEqual(sorted(p.name for p in (library / "a").iterdir()),
                             ["1. One (Dolby Atmos).m4a", "2. Two.m4a"])

    def test_it_is_installed_and_runs_once_waves_has_quit(self):
        with fake_build() as build:
            wrapper_step.install_app_wrappers()
            installed = build.path("/usr/local/lib/x86-64-setup/waves/atmos_titles.py")
            self.assertEqual(installed.read_text(), SCRIPT.read_text())
            self.assertTrue(installed.stat().st_mode & 0o111)
        launcher = (PROJECT_ROOT / "config/app/Waves/Waves.sh").read_text()
        self.assertLess(launcher.index('/opt/waves/Waves "$@" || status=$?'),
                        launcher.index("/usr/local/lib/x86-64-setup/waves/atmos_titles.py"))
        self.assertNotIn("exec bwrap", launcher)


if __name__ == "__main__":
    unittest.main()
