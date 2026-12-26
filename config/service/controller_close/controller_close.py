#!/usr/bin/python
"""Start + Select on any controller closes the window in front, as Alt+F4 does, but never the Digital Play
Interface (close_window.js, a KWin script run once per press).

The one combo that closes a game, whatever started it, RetroArch's included: its own
input_quit_gamepad_combo, which adds up all the controllers' buttons, is off on the PCs
(config/app/RetroArch/pc-settings.cfg; the Android devices keep it).
Read from every joystick's evdev node, which the session's user may read (uaccess), whatever else has
the controller open (the game, SDL, Proton): only read, never grabbed. Each controller on its own: one
player's Start and another's Select don't add up. The Steam Deck's own controls are left to
x86-64-setup-steam-button (config/host/deck/steam_button.py), which reads its hidraw and runs
`x86-64-setup-controller-close close`: its evdev node goes silent once a program opens its hidraw. Read its log with journalctl --user -t x86-64-setup-controller-close.
"""

import os
from pathlib import Path
import select
import struct
import subprocess
import time

INPUT = Path("/sys/class/input")
EVENT = struct.Struct("llHHi")  # struct input_event: time (2 longs), type, code, value
EV_KEY = 0x01
BTN_SELECT = 0x13A
BTN_START = 0x13B
DECK_CONTROLLER = ("28de", "1205")  # Valve's Steam Deck controller: the Deck's watcher reads it
RESCAN_SECONDS = 3  # A controller connected meanwhile is watched within this
QUIET_SECONDS = 2  # After a close, nothing for this long: one press closes one window
CLOSE_SCRIPT = "/usr/local/lib/x86-64-setup/controller_close_window.js"  # close_window.js
SCRIPT_NAME = "x86-64-setup-controller-close"
SCRIPTING = ["busctl", "--user", "call", "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting"]


def joysticks(sysfs: Path = INPUT) -> list[str]:
    """The event nodes of the joysticks (those with a js* sibling), but the Deck's own controller."""
    found = []
    for event in sorted(sysfs.glob("event*")):
        device = event / "device"
        if not any(device.glob("js*")):
            continue
        try:
            ids = ((device / "id/vendor").read_text().strip(), (device / "id/product").read_text().strip())
        except OSError:
            ids = ("", "")
        if ids != DECK_CONTROLLER:
            found.append(f"/dev/input/{event.name}")
    return found


class Combo:
    """One controller's Start and Select."""

    def __init__(self):
        self.start = self.select = False

    def press(self, event_type: int, code: int, value: int) -> bool:
        """Take one event; True when it completes Start + Select (a new press, not a key repeat)."""
        if event_type != EV_KEY or code not in (BTN_START, BTN_SELECT):
            return False
        if code == BTN_START:
            self.start = value != 0
        else:
            self.select = value != 0
        return value == 1 and self.start and self.select


def kwin(*args: str) -> str:
    return subprocess.run(args, capture_output=True, text=True, check=True).stdout.strip()


def close_window() -> None:
    """Run close_window.js once: load it, run it, unload it."""
    print("Start + Select: closing the window in front", flush=True)
    subprocess.run([*SCRIPTING, "unloadScript", "s", SCRIPT_NAME], capture_output=True)  # A run left half-done
    try:
        script_id = kwin(*SCRIPTING, "loadScript", "ss", CLOSE_SCRIPT, SCRIPT_NAME).split()[-1]  # "i 3"
        kwin("busctl", "--user", "call", "org.kde.KWin", f"/Scripting/Script{script_id}", "org.kde.kwin.Script", "run")
    except (subprocess.CalledProcessError, IndexError) as error:
        print(f"KWin didn't run the script: {getattr(error, 'stderr', error)}", flush=True)
    finally:
        subprocess.run([*SCRIPTING, "unloadScript", "s", SCRIPT_NAME], capture_output=True)


def main() -> None:
    devices: dict[int, tuple[str, Combo]] = {}  # fd -> (path, its combo)
    last_scan = 0.0
    quiet_until = 0.0
    while True:
        if time.monotonic() - last_scan >= RESCAN_SECONDS:
            last_scan = time.monotonic()
            open_paths = {path for path, _ in devices.values()}
            for path in joysticks():
                if path in open_paths:
                    continue
                try:
                    devices[os.open(path, os.O_RDONLY | os.O_NONBLOCK)] = (path, Combo())
                    print(f"Watching {path}", flush=True)
                except OSError:
                    continue
        ready, _, _ = select.select(list(devices), [], [], RESCAN_SECONDS)
        for fd in ready:
            path, combo = devices[fd]
            try:
                data = os.read(fd, EVENT.size * 64)
            except BlockingIOError:
                continue
            except OSError:
                data = b""
            if not data:  # Disconnected
                os.close(fd)
                del devices[fd]
                print(f"Gone: {path}", flush=True)
                continue
            for offset in range(0, len(data) - EVENT.size + 1, EVENT.size):
                _, _, event_type, code, value = EVENT.unpack_from(data, offset)
                if combo.press(event_type, code, value) and time.monotonic() >= quiet_until:
                    quiet_until = time.monotonic() + QUIET_SECONDS
                    close_window()


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["close"]:  # The Deck's watcher: its own Start + Select
        close_window()
    else:
        main()
