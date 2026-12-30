#!/usr/bin/python
"""Wikimedia Commons' Featured, Quality and Valued images on the TV, instead of its screen turning off.

While a Sony TV is plugged in (found as config/home/.local/bin/screen-profile finds
it), the screen is never dimmed nor turned off: the TV would show "No signal" and,
its HDMI input gone, stop playing the machine's sound. After IDLE_SECONDS without a
key or mouse move (swayidle, through KWin's ext-idle-notify), every screen shows
one picture after another, picked at random, SLIDE_SECONDS each, crossfading. No
caption. Whatever plays keeps playing. What already keeps the screen on keeps the
pictures away (a video, a game: PowerDevil's screen inhibitions, and Wayland's idle
inhibitors, which swayidle honors). A key or a mouse move closes them. Without the
TV, nothing changes: the screen dims and turns off as before.

The pictures: Commons' Featured pictures (voted the best of Commons), Quality images
(voted technically good: sharp, well exposed) and Valued images (voted the most useful
of their subject) that are photographs (a JPEG with its camera's make or model) in
landscape, at least MIN_WIDTH wide: about 250,000. They are picked at random by Commons'
search (BATCH at a time, each search made unlike the last: Commons would give the same answer
again) as they are needed: about one repeat in two hours of pictures (picks don't know of each other). Each is downloaded scaled to MIN_WIDTH while the one
before it is shown, and kept in memory only: nothing is listed or downloaded beforehand,
nothing written to disk. Offline, the screen stays black and Commons is tried again
every OFFLINE_RETRY seconds: one line in the log.
Nothing is polled: the TV is looked for at each DRM hotplug event (udevadm monitor), PowerDevil's
inhibitions read when they change (its ActiveInhibitions property's PropertiesChanged) or idle starts.
Read its log with journalctl --user -t x86-64-setup-tv-screensaver.
"""

import functools
import importlib.machinery
import importlib.util
import json
import logging
from pathlib import Path
import random
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from PyQt6.QtCore import (QEasingCurve, QMetaType, QObject, QProcess, QRectF, Qt, QTimer, QVariantAnimation, pyqtSignal,
                          pyqtSlot)
from PyQt6.QtDBus import QDBusArgument, QDBusConnection, QDBusInterface, QDBusMessage
from PyQt6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QWidget

APP_ID = "x86-64-setup-tv-screensaver"  # Wayland app_id: the KWin rule (build/ob_configure_display.py) keeps it above
IDLE_SECONDS = 600  # Idle time before the pictures: PowerDevil's own screen-off delay
SLIDE_SECONDS = 10
FADE_MS = 1200
SETTLE_MS = 1000  # A burst of DRM events (the TV coming, its input format changing): one check after it
AHEAD = 1  # Pictures downloaded ahead of the one shown (in memory): the next one, ready as it is due
OFFLINE_RETRY = 60  # Seconds between tries while Commons can't be reached
FAILED_PAUSE = 2  # Seconds before the next picture when one couldn't be had

COMMONS_API = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "x86-64-setup-tv-screensaver/1.0 (personal screensaver)"  # Wikimedia asks for a named client
MIN_WIDTH = 3840
LANDSCAPE = (1.3, 2.4)  # Width over height: wider than 4:3, not a panorama
# Commons' search: the Featured pictures, Quality and Valued images wide enough (in any of the three);
# suits() keeps the photographs in landscape among them
SEARCH = ('incategory:"Featured_pictures_on_Wikimedia_Commons|Quality_images|Valued_images_sorted_by_promotion_date"'
          f' filemime:image/jpeg filew:>{MIN_WIDTH - 1}')
BATCH = 10  # Pictures a search gives: about three in four suit

SCREEN_PROFILE = Path("/home/max/.local/bin/screen-profile")  # Knows the TV by its EDID
AGENT = ("org.kde.Solid.PowerManagement.PolicyAgent", "/org/kde/Solid/PowerManagement/PolicyAgent",
         "org.kde.Solid.PowerManagement.PolicyAgent")
CHANGE_SCREEN_SETTINGS = 4  # PowerDevil's PolicyAgent::ChangeScreenSettings: dimming and turning off
SCREEN_KIND = "idle"  # How ActiveInhibitions names a ChangeScreenSettings hold (a sleep one is "sleep")
INHIBITION_NAME = "TV screensaver"

log = logging.getLogger(APP_ID)


# --- The TV ---

@functools.cache
def _tv_profile():
    loader = importlib.machinery.SourceFileLoader("screen_profile", str(SCREEN_PROFILE))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def tv_plugged_in() -> bool:
    """Whether a Sony TV is plugged into any of this machine's outputs."""
    try:
        return bool(_tv_profile().tv_connectors())
    except (OSError, ImportError, SyntaxError) as error:
        log.warning("Could not look for the TV: %s", error)
        return False


def others_keep_screen_on(inhibitions: list) -> bool:
    """Whether an inhibition of PowerDevil's but ours keeps the screen on.

    inhibitions: ActiveInhibitions, as (kind, app, reason, mode, flags) lists. The kind
    tells a screen hold from a sleep one: the last number isn't the types asked for."""
    return any(len(entry) >= 2 and entry[0] == SCREEN_KIND and entry[1] != INHIBITION_NAME
               for entry in inhibitions)


def active_inhibitions() -> list:
    result = subprocess.run(
        ["busctl", "--user", "--json=short", "get-property", *AGENT, "ActiveInhibitions"],
        capture_output=True, text=True, timeout=10, check=True)
    return json.loads(result.stdout)["data"]


# --- The pictures ---

class Offline(Exception):
    """Commons can't be reached at all (no network, no DNS): no picture can be downloaded."""


def fetch(url: str, timeout: int = 60, tries: int = 4) -> bytes:
    """url's content; Wikimedia's "too many requests" waits as long as it asks, then tries again."""
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}),
                                        timeout=timeout) as answer:
                return answer.read()
        except urllib.error.HTTPError as error:
            if error.code != 429 or attempt == tries - 1:
                raise
            wait = error.headers.get("Retry-After", "")
            time.sleep(min(int(wait), 300) if wait.isdigit() else 30 * (attempt + 1))
    raise AssertionError("unreachable")


def commons(**params) -> dict:
    query = urllib.parse.urlencode({"action": "query", "format": "json", "formatversion": 2, **params})
    return json.loads(fetch(f"{COMMONS_API}?{query}"))


def suits(info: dict) -> bool:
    """Whether a picture's imageinfo (size, mime, commonmetadata) is a landscape 4K photograph."""
    width, height = info.get("width", 0), info.get("height", 0)
    if info.get("mime") != "image/jpeg" or width < MIN_WIDTH or not height:
        return False
    if not LANDSCAPE[0] <= width / height <= LANDSCAPE[1]:
        return False
    metadata = {entry.get("name"): entry.get("value") for entry in info.get("commonmetadata") or []}
    return bool(metadata.get("Make") or metadata.get("Model"))  # A camera's: not a scan, map or drawing


def random_pictures() -> list[str]:
    """The addresses, scaled to MIN_WIDTH, of the pictures that suit among BATCH pictures
    Commons' search picks at random."""
    # Commons gives the same answer to the same request for a while, random sort or not: requestid,
    # new each time, makes every search a new one (else the same BATCH pictures come again and again)
    answer = commons(generator="search", gsrsearch=SEARCH, gsrnamespace=6, gsrsort="random", gsrlimit=BATCH,
                     prop="imageinfo", iiprop="size|mime|commonmetadata|url", iiurlwidth=MIN_WIDTH,
                     requestid=random.getrandbits(64))
    infos = ((page.get("imageinfo") or [None])[0] for page in answer.get("query", {}).get("pages", []))
    return [info["thumburl"] for info in infos if info and info.get("thumburl") and suits(info)]


class Pictures(QObject):
    """Downloads the pictures, picked at random, in a thread: each one as the one before it is
    shown, kept in memory only."""

    ready = pyqtSignal(QImage)

    def __init__(self):
        super().__init__()
        self.wanted = threading.Semaphore(0)
        self.stopped = threading.Event()
        self.offline = False  # Said once in the log, not at each try
        self.found: list[str] = []  # Addresses from the last search, not downloaded yet
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        for _ in range(AHEAD + 1):
            self.wanted.release()

    def stop(self) -> None:
        self.stopped.set()
        self.wanted.release()

    def taken(self) -> None:
        """One picture was shown: download one more."""
        self.wanted.release()

    def run(self) -> None:
        while True:
            self.wanted.acquire()
            picture = None
            while picture is None:
                if self.stopped.is_set():
                    return
                try:
                    picture = self.next_picture()
                except Offline as error:
                    if not self.offline:
                        log.warning("Commons unreachable, trying again every minute: %s", error)
                    self.offline = True
                    self.stopped.wait(OFFLINE_RETRY)
                    continue
                if picture is None:
                    self.stopped.wait(FAILED_PAUSE)  # Not a series of requests Commons would refuse
            if self.stopped.is_set():
                return
            self.ready.emit(picture)

    def next_picture(self) -> QImage | None:
        """A picture downloaded now, or None if it couldn't be (the next one is tried)."""
        try:
            if not self.found:
                self.found = random_pictures()
                random.shuffle(self.found)
                if not self.found:
                    return None
            data = fetch(self.found.pop())
        except urllib.error.HTTPError as error:
            log.warning("Commons answered: %s", error)
            return None
        except urllib.error.URLError as error:  # No answer at all
            raise Offline(error.reason) from error
        except (OSError, ValueError, KeyError) as error:
            log.warning("A picture unavailable: %s", error)
            return None
        if self.offline:
            log.info("Commons reachable again")
            self.offline = False
        picture = QImage.fromData(data)
        return None if picture.isNull() else picture


# --- The screens ---

def cover(image: QImage, width: int, height: int) -> QImage:
    """image scaled to fill width x height, its middle kept."""
    scaled = image.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                          Qt.TransformationMode.SmoothTransformation)
    return scaled.copy((scaled.width() - width) // 2, (scaled.height() - height) // 2, width, height)


class Slide(QWidget):
    """One screen's images, the new one fading in over the last."""

    dismissed = pyqtSignal()

    def __init__(self, screen):
        super().__init__()
        self.setWindowTitle("TV screensaver")
        self.setCursor(Qt.CursorShape.BlankCursor)
        self.setMouseTracking(True)
        self.setScreen(screen)
        self.setGeometry(screen.geometry())
        self.current = self.previous = None
        self.opened = time.monotonic()
        self.pointer = None
        self.fade = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=FADE_MS)
        self.fade.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self.fade.valueChanged.connect(self.update)

    def show_image(self, image: QImage) -> None:
        ratio = self.devicePixelRatioF()
        pixmap = QPixmap.fromImage(cover(image, round(self.width() * ratio), round(self.height() * ratio)))
        pixmap.setDevicePixelRatio(ratio)
        self.previous, self.current = self.current, pixmap
        self.fade.stop()
        self.fade.start()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("black"))
        area = QRectF(self.rect())
        if self.previous is not None:
            painter.drawPixmap(area, self.previous, QRectF(self.previous.rect()))
        if self.current is not None:
            fading = self.fade.state() == QVariantAnimation.State.Running
            painter.setOpacity(float(self.fade.currentValue()) if fading else 1.0)
            painter.drawPixmap(area, self.current, QRectF(self.current.rect()))

    # The window's own input closes it at once; swayidle's resume would, a moment later.
    def keyPressEvent(self, event):
        self.dismissed.emit()

    def mousePressEvent(self, event):
        self.dismissed.emit()

    def mouseMoveEvent(self, event):
        position = event.globalPosition()
        if self.pointer is None or time.monotonic() - self.opened < 1:
            self.pointer = position  # Where the pointer is as the window opens is no move
            return
        if abs(position.x() - self.pointer.x()) + abs(position.y() - self.pointer.y()) > 4:
            self.dismissed.emit()


class Screensaver(QObject):
    def __init__(self, idle_seconds: int, now: bool = False):
        super().__init__()
        self.idle = now
        self.tv = False
        self.cookie = None
        self.slides: list[Slide] = []
        self.images = None
        self.agent = QDBusInterface(*AGENT, QDBusConnection.sessionBus())
        self.advance = QTimer(self, interval=SLIDE_SECONDS * 1000)
        self.advance.timeout.connect(self.next_image)
        self.waiting: list[QImage] = []
        self.due = True  # The next image is to show as soon as it is downloaded
        self.settle = QTimer(self, interval=SETTLE_MS, singleShot=True)
        self.settle.timeout.connect(self.check)
        self.hotplug = QProcess(self)
        self.hotplug.readyReadStandardOutput.connect(self.hotplugged)
        self.hotplug.finished.connect(lambda *_: QTimer.singleShot(10_000, self.start_hotplug))
        self.start_hotplug()
        QDBusConnection.sessionBus().connect(AGENT[0], AGENT[1], "org.freedesktop.DBus.Properties",
                                             "PropertiesChanged", self.inhibitions_changed)
        self.idle_seconds = idle_seconds
        self.swayidle = QProcess(self)
        self.swayidle.readyReadStandardOutput.connect(self.idle_events)
        # KWin restarted, say: idle times are asked for again
        self.swayidle.finished.connect(lambda *_: QTimer.singleShot(10_000, self.start_swayidle))
        self.swayidle.errorOccurred.connect(self.swayidle_failed)
        self.start_swayidle()
        self.check()

    def start_hotplug(self) -> None:
        self.hotplug.start("udevadm", ["monitor", "--udev", "--subsystem-match=drm"])

    def hotplugged(self) -> None:
        self.hotplug.readAllStandardOutput()
        self.settle.start()  # Restarted by each event of a burst

    @pyqtSlot(QDBusMessage)
    def inhibitions_changed(self, message: QDBusMessage) -> None:
        if self.idle and self.tv:
            self.check()

    def start_swayidle(self) -> None:
        self.swayidle.start("swayidle", ["-w", "timeout", str(self.idle_seconds), "echo idle",
                                         "resume", "echo active"])

    def swayidle_failed(self, error) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            log.warning("swayidle could not start: the images never come")
            QTimer.singleShot(60_000, self.start_swayidle)

    def idle_events(self) -> None:
        for line in bytes(self.swayidle.readAllStandardOutput()).decode().split():
            self.idle = line == "idle"
        self.check()

    def check(self) -> None:
        self.tv = tv_plugged_in()
        self.hold_screen(self.tv)
        if self.idle and self.tv:
            try:
                busy = others_keep_screen_on(active_inhibitions())
            except (OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
                log.warning("Could not read PowerDevil's inhibitions: %s", error)
                busy = False
            self.show(not busy)
        else:
            self.show(False)

    def hold_screen(self, hold: bool) -> None:
        """Keep PowerDevil from dimming and turning the screen off, or let it again."""
        if hold and self.cookie is None:
            reply = self.agent.call("AddInhibition", QDBusArgument(CHANGE_SCREEN_SETTINGS, QMetaType.Type.UInt.value),
                                    INHIBITION_NAME, "Pictures on the TV instead of no signal")
            if reply.arguments():
                self.cookie = reply.arguments()[0]
                log.info("TV plugged in: the screen stays on")
            else:
                log.warning("PowerDevil refused the inhibition: %s", reply.errorMessage())
        elif not hold and self.cookie is not None:
            self.agent.call("ReleaseInhibition", QDBusArgument(self.cookie, QMetaType.Type.UInt.value))
            self.cookie = None
            log.info("No TV: the screen dims and turns off again")

    def show(self, shown: bool) -> None:
        if shown == bool(self.slides):
            return
        if shown:
            log.info("Showing the pictures")
            images = self.images = Pictures()
            # A closed session's thread may still finish a download: only this one's count
            images.ready.connect(lambda image: self.downloaded(images, image))
            self.waiting, self.due = [], True
            for screen in QGuiApplication.screens():
                slide = Slide(screen)
                slide.dismissed.connect(self.dismiss)
                slide.showFullScreen()
                slide.activateWindow()
                self.slides.append(slide)
        else:
            log.info("Pictures closed")
            self.advance.stop()
            self.images.stop()
            self.images = None
            for slide in self.slides:
                slide.close()
                slide.deleteLater()
            self.slides = []

    def dismiss(self) -> None:
        self.idle = False
        self.show(False)

    def downloaded(self, images: Pictures, image: QImage) -> None:
        if images is not self.images:
            return
        self.waiting.append(image)
        if self.due:
            self.next_image()

    def next_image(self) -> None:
        if not self.waiting:
            self.due = True  # Shown as soon as it arrives
            self.advance.stop()
            return
        self.due = False
        image = self.waiting.pop(0)
        for slide in self.slides:
            slide.show_image(image)
        self.images.taken()
        self.advance.start()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    now = "--now" in sys.argv  # Show the images at once (to try it): a key or a mouse move closes them
    app = QApplication(sys.argv)
    app.setDesktopFileName(APP_ID)
    app.setQuitOnLastWindowClosed(False)
    keep = Screensaver(IDLE_SECONDS, now=now)  # noqa: F841 (kept alive with the loop)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
