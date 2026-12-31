#!/usr/bin/python
"""The Deck's Steam button opens the Digital Play Interface, fullscreen, when it isn't open already; View + Menu (Select +
Start) closes the window in front, as every other controller's Home and Start + Select do
(config/service/controller_close/controller_close.py, which leaves the Deck's own controls to this and does both
for it: `x86-64-setup-controller-close open` and `... close`).

The controller's raw HID interface (hidraw) sends its state about 250 times a second, in desktop (lizard) mode too:
its evdev gamepad (hid-steam) reports nothing in that mode. This only reads those reports, it never writes to the
controller, so the trackpads keep moving the mouse and Steam or the interface (SDL) can still use the controller.
Nothing is polled: without the controller (at login, after a sleep or a reset took it away) this waits for udev to
add it (udevadm monitor), then reads its reports as they come.
Read its log with journalctl --user -t x86-64-setup-steam-button.
"""

from collections.abc import Iterable
import os
from pathlib import Path
import select
import signal
import subprocess
import time

HIDRAW = Path("/sys/class/hidraw")
DECK_HID_ID = "000028DE:00001205"  # Valve's Steam Deck controller
DECK_DEVPATH = ":28DE:1205."  # The same in a udev event's DEVPATH (.../0003:28DE:1205.0005/hidraw/hidraw3)
UDEV_MONITOR = ["udevadm", "monitor", "--udev", "--subsystem-match=hidraw", "--property"]
STATE_REPORT = 0x09  # A report's third byte: the controller's state (buttons, sticks, trackpads)
STEAM_BUTTON = (9, 0x20)  # Byte and bit of the Steam button (hid-steam: BTN_MODE)
SELECT_BUTTON = (9, 0x10)  # View (hid-steam: BTN_SELECT)
START_BUTTON = (9, 0x40)  # Menu (hid-steam: BTN_START)
CLOSE_WINDOW = ["/usr/local/bin/x86-64-setup-controller-close", "close"]
OPEN_INTERFACE = ["/usr/local/bin/x86-64-setup-controller-close", "open"]  # Unless it's open already
SETTLE_SECONDS = 2  # After a press, the Steam button does nothing for this long: one press, one start
PROBE_SECONDS = 1  # An interface that sends no report in this long is the keyboard's or the mouse's


def is_state_report(report: bytes) -> bool:
    return len(report) >= 64 and report[0] == 0x01 and report[2] == STATE_REPORT


def pressed(report: bytes, button: tuple[int, int]) -> bool:
    byte, bit = button
    return is_state_report(report) and bool(report[byte] & bit)


def steam_pressed(report: bytes) -> bool:
    return pressed(report, STEAM_BUTTON)


def close_pressed(report: bytes) -> bool:
    """View and Menu (Select and Start) both held."""
    return pressed(report, SELECT_BUTTON) and pressed(report, START_BUTTON)


def deck_hidraws() -> list[Path]:
    devices = []
    for node in sorted(HIDRAW.glob("hidraw*")):
        try:
            uevent = (node / "device/uevent").read_text()
        except OSError:
            continue
        if DECK_HID_ID in uevent.upper():
            devices.append(Path("/dev") / node.name)
    return devices


def open_controller() -> int | None:
    """The Deck's interface that sends state reports (the other two are its keyboard and mouse)."""
    for device in deck_hidraws():
        try:
            fd = os.open(device, os.O_RDONLY)
        except OSError:
            continue
        try:
            ready, _, _ = select.select([fd], [], [], PROBE_SECONDS)
            if ready and is_state_report(os.read(fd, 64)):
                print(f"Watching {device}", flush=True)
                return fd
        except OSError:  # Going away as it was opened
            pass
        os.close(fd)
    return None


def listening_monitor() -> subprocess.Popen:
    """udevadm monitor, once it listens: it prints its UDEV line after joining udev's events, so a controller added
    from then on is in its output."""
    monitor = subprocess.Popen(UDEV_MONITOR, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
    for line in monitor.stdout:
        if line.startswith("UDEV - "):
            return monitor
    raise RuntimeError("udevadm monitor ended before it listened")


def wait_for_controller(lines: Iterable[str]) -> None:
    """Until udev (rules applied: its ACL included) has added one of the Deck's hidraw interfaces."""
    event = {}
    for line in lines:
        key, equals, value = line.strip().partition("=")
        if equals:
            event[key] = value
        elif not line.strip():  # An event's properties end with an empty line
            if event.get("ACTION") == "add" and DECK_DEVPATH in event.get("DEVPATH", "").upper():
                return
            event = {}
    raise RuntimeError("udevadm monitor ended")


def find_controller() -> int:
    """The controller, opened: the monitor listens before the first look, so one added in between isn't missed."""
    monitor = listening_monitor()
    try:
        while (fd := open_controller()) is None:
            print("Waiting for the controller", flush=True)
            wait_for_controller(monitor.stdout)
        return fd
    finally:
        monitor.kill()
        monitor.wait()


def watch(fd: int) -> None:
    held = close_held = False
    quiet_until = 0.0
    while True:
        report = os.read(fd, 64)
        if not is_state_report(report):
            continue
        closing = close_pressed(report)
        if closing and not close_held:
            subprocess.Popen(CLOSE_WINDOW, stdin=subprocess.DEVNULL)
        close_held = closing
        pressed = steam_pressed(report)
        if pressed and not held and time.monotonic() >= quiet_until:
            subprocess.Popen(OPEN_INTERFACE, stdin=subprocess.DEVNULL)
            quiet_until = time.monotonic() + SETTLE_SECONDS
        held = pressed


def main() -> None:
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)  # The launches aren't waited for: no zombies once they end
    while True:
        fd = find_controller()
        try:
            watch(fd)
        except OSError as error:  # The controller went away (sleep, a reset): look for it again
            print(f"Lost the controller: {error}", flush=True)
        finally:
            os.close(fd)


if __name__ == "__main__":
    main()
