"""config/service/tv_screensaver/tv_screensaver.py: Commons' Featured pictures on the TV instead of
its screen turning off."""

import importlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
import urllib.error
from unittest import mock

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage

from util.testing import fake_build

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("tv_screensaver", ROOT / "config/service/tv_screensaver/tv_screensaver.py")
tv_screensaver = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tv_screensaver)
services = importlib.import_module("build.nb_setup_app_services")


def picture(title, width=6000, height=4000, mime="image/jpeg", camera=True):
    metadata = [{"name": "Make", "value": "Nikon"}] if camera else [{"name": "Software", "value": "GIMP"}]
    return {"title": title, "imageinfo": [{"width": width, "height": height, "mime": mime,
                                           "commonmetadata": metadata}]}


class PicturesTests(unittest.TestCase):
    def test_only_landscape_4k_photographs_are_listed(self) -> None:
        pages = [{"query": {"pages": [
            picture("File:Lake.jpg"),
            picture("File:Small.jpg", width=1920, height=1080),
            picture("File:Tower.jpg", width=4000, height=6000),  # Portrait
            picture("File:Panorama.jpg", width=20000, height=3000),
            picture("File:Map.png", mime="image/png"),
            picture("File:Engraving.jpg", camera=False),
            {"title": "File:No info.jpg"},  # Its imageinfo comes on a later page
        ]}}, {"query": {"pages": [picture("File:Lake.jpg"), picture("File:Dunes.jpg")]}}]
        self.assertEqual(tv_screensaver.featured(pages), ["File:Dunes.jpg", "File:Lake.jpg"])

    def test_a_fresh_list_is_used_as_it_is(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "featured.json"
            path.write_text(json.dumps(["File:Lake.jpg"]))
            with mock.patch.object(tv_screensaver, "featured", side_effect=AssertionError("asked Commons")):
                self.assertEqual(tv_screensaver.picture_names(path), ["File:Lake.jpg"])

    def test_an_old_list_is_made_again(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "featured.json"
            path.write_text(json.dumps(["File:Lake.jpg"]))
            week_ago = time.time() - tv_screensaver.LIST_MAX_AGE - 1
            os.utime(path, (week_ago, week_ago))
            with mock.patch.object(tv_screensaver, "featured", return_value=["File:Dunes.jpg"]):
                self.assertEqual(tv_screensaver.picture_names(path), ["File:Dunes.jpg"])
            self.assertEqual(json.loads(path.read_text()), ["File:Dunes.jpg"])

    def test_the_old_list_stays_while_commons_is_unreachable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "featured.json"
            path.write_text(json.dumps(["File:Lake.jpg"]))
            os.utime(path, (0, 0))
            with mock.patch.object(tv_screensaver, "featured", side_effect=OSError("offline")):
                self.assertEqual(tv_screensaver.picture_names(path), ["File:Lake.jpg"])

    def test_the_cache_keeps_the_pictures_used_last(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            for age, name in enumerate(["new", "middle", "old"]):
                (cache / f"{name}.jpg").write_bytes(b"")
                os.utime(cache / f"{name}.jpg", (1000 - age, 1000 - age))
            (cache / "featured.json").write_text("[]")
            tv_screensaver.prune_cache(keep=2, cache=cache)
            self.assertEqual(sorted(p.name for p in cache.iterdir()), ["featured.json", "middle.jpg", "new.jpg"])

    def shown_from_cache(self, names) -> None:
        """A cached picture is shown while names (picture_names) has none to give."""
        with tempfile.TemporaryDirectory() as tmp:
            image = QImage(8, 4, QImage.Format.Format_RGB32)
            image.fill(0)
            self.assertTrue(image.save(str(Path(tmp) / "lake.jpg")))
            (Path(tmp) / "broken.jpg").write_bytes(b"")
            shown = threading.Event()
            with mock.patch.object(tv_screensaver, "CACHE", Path(tmp)), \
                    mock.patch.object(tv_screensaver, "picture_names", names):
                pictures = tv_screensaver.Pictures()
                pictures.ready.connect(lambda _: shown.set(), Qt.ConnectionType.DirectConnection)
                try:
                    self.assertTrue(shown.wait(10))
                finally:
                    pictures.stop()
                    pictures.thread.join(10)
                self.assertFalse(pictures.thread.is_alive())

    def test_cached_pictures_are_shown_while_the_list_is_made(self) -> None:
        made = threading.Event()
        self.addCleanup(made.set)

        def names():
            made.wait(30)
            return []

        self.shown_from_cache(names)

    def test_cached_pictures_are_shown_without_a_list(self) -> None:
        self.shown_from_cache(list)

    def test_offline_it_tries_one_picture_a_round_and_says_so_once(self) -> None:
        # Offline, a round once tried each of 13,000 names, a log line each, then again a minute later
        offline = urllib.error.URLError(OSError(-2, "Name or service not known"))
        names = [f"File:Picture {number}.jpg" for number in range(1000)]
        with mock.patch.object(tv_screensaver, "commons", side_effect=offline) as commons, \
                self.assertLogs(tv_screensaver.log, "WARNING") as logged:
            self.shown_from_cache(lambda: names)
        self.assertEqual(commons.call_count, 1)
        self.assertEqual(len(logged.output), 1)
        self.assertIn("Commons unreachable", logged.output[0])


class ScreenTests(unittest.TestCase):
    # As PowerDevil lists them: kde-inhibit --power --screenSaver, as a game runs, holds both kinds
    def test_a_video_or_a_game_keeps_the_pictures_away(self) -> None:
        game = [["sleep", "Running Script", "sh", "block", 3], ["idle", "Running Script", "sh", "block", 3]]
        self.assertTrue(tv_screensaver.others_keep_screen_on(game))

    def test_music_does_not(self) -> None:
        music = ["sleep", "/opt/brave-bin/brave", "Playing audio", "block", 3]
        self.assertFalse(tv_screensaver.others_keep_screen_on([music]))

    def test_its_own_inhibition_does_not(self) -> None:
        own = ["idle", tv_screensaver.INHIBITION_NAME, "Pictures on the TV", "block", 3]
        self.assertFalse(tv_screensaver.others_keep_screen_on([own]))

    def test_the_tv_is_found_as_the_display_profile_finds_it(self) -> None:
        tv_screensaver._tv_profile.cache_clear()
        profile = ROOT / "config/home/.local/bin/screen-profile"
        with mock.patch.object(tv_screensaver, "SCREEN_PROFILE", profile):
            module = tv_screensaver._tv_profile()
            with mock.patch.object(module, "tv_connectors", return_value={"HDMI-A-1": "edid"}):
                self.assertTrue(tv_screensaver.tv_plugged_in())
            with mock.patch.object(module, "tv_connectors", return_value={}):
                self.assertFalse(tv_screensaver.tv_plugged_in())
        tv_screensaver._tv_profile.cache_clear()

    def test_the_kwin_rule_names_its_window(self) -> None:
        display = importlib.import_module("build.ob_configure_display")
        self.assertEqual(display._TV_SCREENSAVER_ABOVE["wmclass"], tv_screensaver.APP_ID)


class InstallTests(unittest.TestCase):
    def test_runs_with_every_plasma_session(self) -> None:
        with fake_build() as build:
            services.setup_tv_screensaver()
            script = build.path("/usr/local/bin/x86-64-setup-tv-screensaver")
            self.assertTrue(script.exists())
            self.assertTrue(os.access(script, os.X_OK))
            unit = build.read("/etc/systemd/user/x86-64-setup-tv-screensaver.service")
            self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-tv-screensaver", unit)
            self.assertIn("WantedBy=plasma-workspace.target", unit)
            wants = build.path("/etc/systemd/user/plasma-workspace.target.wants/x86-64-setup-tv-screensaver.service")
            self.assertTrue(wants.is_symlink())


if __name__ == "__main__":
    unittest.main()
