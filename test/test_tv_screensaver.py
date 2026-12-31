"""config/service/tv_screensaver/tv_screensaver.py: Commons' Featured, Quality and Valued
images on the TV instead of its screen turning off."""

import importlib
import importlib.util
import os
from pathlib import Path
import threading
import unittest
import urllib.error
from unittest import mock

from PyQt6.QtCore import QBuffer, QIODevice, Qt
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
                                           "commonmetadata": metadata, "thumburl": f"https://thumb/{title}"}]}


def jpeg() -> bytes:
    image = QImage(8, 4, QImage.Format.Format_RGB32)
    image.fill(0)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "JPG")
    return bytes(buffer.data())


class PicturesTests(unittest.TestCase):
    def test_only_landscape_4k_photographs_are_shown(self) -> None:
        answer = {"query": {"pages": [
            picture("File:Lake.jpg"),
            picture("File:Small.jpg", width=1920, height=1080),
            picture("File:Tower.jpg", width=4000, height=6000),  # Portrait
            picture("File:Panorama.jpg", width=20000, height=3000),
            picture("File:Map.png", mime="image/png"),
            picture("File:Engraving.jpg", camera=False),
            {"title": "File:No info.jpg"},
        ]}}
        with mock.patch.object(tv_screensaver, "commons", return_value=answer) as commons:
            self.assertEqual(tv_screensaver.random_pictures(), ["https://thumb/File:Lake.jpg"])
        self.assertEqual(commons.call_args.kwargs["gsrsort"], "random")

    def test_each_search_is_a_new_request(self) -> None:
        """Commons answers a request it has seen with the same pictures: no two searches alike."""
        with mock.patch.object(tv_screensaver, "commons", return_value={}) as commons:
            tv_screensaver.random_pictures()
            tv_screensaver.random_pictures()
        first, second = (call.kwargs for call in commons.call_args_list)
        self.assertNotEqual(first, second)

    def shown(self, commons, fetch=None):
        """The pictures emitted within 10 seconds, and the Pictures that emitted them."""
        shown = threading.Event()
        # Its thread starts downloading at once: no picture before ready is connected, or one
        # emitted in between (a busy machine) is never seen
        connected = threading.Event()
        download = fetch or (lambda url: jpeg())

        def fetch_once_connected(url):
            connected.wait(10)
            return download(url)

        with mock.patch.object(tv_screensaver, "commons", commons), \
                mock.patch.object(tv_screensaver, "fetch", fetch_once_connected), \
                mock.patch.object(tv_screensaver, "OFFLINE_RETRY", 0.05), \
                mock.patch.object(tv_screensaver, "FAILED_PAUSE", 0.05):
            pictures = tv_screensaver.Pictures()
            pictures.ready.connect(lambda _: shown.set(), Qt.ConnectionType.DirectConnection)
            connected.set()
            try:
                return shown.wait(10)
            finally:
                pictures.stop()
                pictures.thread.join(10)
                self.assertFalse(pictures.thread.is_alive())

    def test_a_picture_is_downloaded_as_it_is_needed(self) -> None:
        answer = {"query": {"pages": [picture("File:Lake.jpg")]}}
        self.assertTrue(self.shown(mock.Mock(return_value=answer)))

    def test_a_search_without_a_suitable_picture_is_followed_by_another(self) -> None:
        commons = mock.Mock(side_effect=[{"query": {"pages": [picture("File:Map.png", mime="image/png")]}},
                                         {"query": {"pages": [picture("File:Lake.jpg")]}}] * 10)
        self.assertTrue(self.shown(commons))

    def test_offline_it_tries_again_and_says_so_once(self) -> None:
        offline = urllib.error.URLError(OSError(-2, "Name or service not known"))
        answer = {"query": {"pages": [picture("File:Lake.jpg")]}}
        commons = mock.Mock(side_effect=[offline, offline, offline] + [answer] * 10)
        with self.assertLogs(tv_screensaver.log, "INFO") as logged:
            self.assertTrue(self.shown(commons))
        warnings = [line for line in logged.output if line.startswith("WARNING")]
        self.assertEqual(len(warnings), 1)
        self.assertIn("Commons unreachable", warnings[0])
        self.assertTrue(any("reachable again" in line for line in logged.output))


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
