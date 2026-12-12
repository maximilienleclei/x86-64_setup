#!/usr/bin/python
"""The Deck's Steam button opens the Digital Play Interface when it isn't open already.

The controller's raw HID interface (hidraw) sends its state about 250 times a second, in desktop (lizard) mode too:
its evdev gamepad (hid-steam) reports nothing in that mode. This only reads those reports, it never writes to the
controller, so the trackpads keep moving the mouse and Steam or the interface (SDL) can still use the controller.
Read its log with journalctl --user -t x86-64-setup-steam-button.
"""

import os
from pathlib import Path
import select
import signal
import subprocess
import time

HIDRAW = Path("/sys/class/hidraw")
DECK_HID_ID = "000028DE:00001205"  # Valve's Steam Deck controller
STATE_REPORT = 0x09  # A report's third byte: the controller's state (buttons, sticks, trackpads)
STEAM_BUTTON = (9, 0x20)  # Byte and bit of the Steam button (hid-steam: BTN_MODE)
INTERFACE = "/home/max/produce/x86-64_setup/config/app/Digital Play Interface"
LAUNCH = ["/usr/bin/bash", f"{INTERFACE}/run.sh"]
SETTLE_SECONDS = 5  # After a launch, presses are ignored while the interface starts
RETRY_SECONDS = 5


def is_state_report(report: bytes) -> bool:
    return len(report) >= 64 and report[0] == 0x01 and report[2] == STATE_REPORT


def steam_pressed(report: bytes) -> bool:
    byte, bit = STEAM_BUTTON
    return is_state_report(report) and bool(report[byte] & bit)


def is_interface(args: list[str]) -> bool:
    """Whether a process's arguments are the interface's: run.sh, or the Python it starts (main.py)."""
    if any(arg.endswith("/Digital Play Interface/run.sh") for arg in args):
        return True
    return bool(args) and args[0].endswith("/Digital Play Interface/venv/bin/python") and "main.py" in args[1:]


def interface_running(proc: Path = Path("/proc")) -> bool:
    for cmdline in proc.glob("[0-9]*/cmdline"):
        try:
            args = cmdline.read_bytes().decode(errors="replace").split("\0")
        except OSError:
            continue
        if is_interface([arg for arg in args if arg]):
            return True
    return False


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
        ready, _, _ = select.select([fd], [], [], 1)
        if ready and is_state_report(os.read(fd, 64)):
            print(f"Watching {device}", flush=True)
            return fd
        os.close(fd)
    return None


def launch() -> None:
    # In a scope of its own, like Plasma starts apps: it outlives a restart of this service.
    subprocess.Popen(
        ["systemd-run", "--user", "--scope", "--quiet", f"--unit=app-DigitalPlayInterface-{time.time_ns()}", *LAUNCH],
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )


def watch(fd: int) -> None:
    held = False
    quiet_until = 0.0
    while True:
        pressed = steam_pressed(os.read(fd, 64))
        if pressed and not held and time.monotonic() >= quiet_until:
            if interface_running():
                print("Steam button: the interface is already open", flush=True)
            else:
                print("Steam button: opening the interface", flush=True)
                launch()
            quiet_until = time.monotonic() + SETTLE_SECONDS
        held = pressed


def main() -> None:
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)  # The launches aren't waited for: no zombies once they end
    while True:
        fd = open_controller()
        if fd is None:
            time.sleep(RETRY_SECONDS)
            continue
        try:
            watch(fd)
        except OSError as error:  # The controller went away (sleep, a reset): look for it again
            print(f"Lost the controller: {error}", flush=True)
        finally:
            os.close(fd)
        time.sleep(1)


if __name__ == "__main__":
    main()
