"""Controller kill combo monitor: Down + Select, the combo that closes a game everywhere
(RetroArch's input_quit_gamepad_combo on the PCs and the Android devices too).

Read from evdev, so it sees every controller whatever has it open (the game, SDL, Proton).
The D-pad is a hat (ABS_HAT0Y: Xbox, 8BitDo and Switch Pro controllers) or four buttons
(BTN_DPAD_*: the Steam Deck, Joy-Cons); Select is BTN_SELECT on all of them (a Switch
controller's Minus). Each controller is watched on its own: one player's Down and another's
Select don't add up to the combo.
"""

import threading
import time
from pathlib import Path
from typing import Callable

try:
    import evdev
    from evdev import ecodes
    EVDEV_AVAILABLE = True
except ImportError:
    EVDEV_AVAILABLE = False

BTN_SELECT = 0x13a
BTN_DPAD_DOWN = 0x221
ABS_HAT0Y = 0x11    # D-pad as a hat: +1 is down
POLL_TIMEOUT = 0.5
DEVICE_RETRY_DELAY = 2.0
RESCAN_INTERVAL = 3.0  # A controller connected while the game runs is watched within this


def is_controller(keys: list[int], abs_codes: list[int]) -> bool:
    """A device that has a Select button and a D-pad (a hat or buttons)."""
    return BTN_SELECT in keys and (BTN_DPAD_DOWN in keys or ABS_HAT0Y in abs_codes)


def find_controllers(skip: set[str] = frozenset()) -> list:
    """The controllers' devices, but those whose path is in skip (already open)."""
    if not EVDEV_AVAILABLE:
        return []
    controllers = []
    for event_file in Path("/dev/input").glob("event*"):
        if str(event_file) in skip:
            continue
        try:
            device = evdev.InputDevice(str(event_file))
            caps = device.capabilities()
            keys = caps.get(ecodes.EV_KEY, [])
            abs_codes = [a[0] if isinstance(a, tuple) else a for a in caps.get(ecodes.EV_ABS, [])]
            if is_controller(keys, abs_codes):
                controllers.append(device)
            else:
                device.close()
        except (PermissionError, OSError):
            continue
    return controllers


class ComboState:
    """One controller's Down and Select."""

    def __init__(self):
        self.down = False
        self.select = False

    def handle(self, event_type: int, code: int, value: int) -> bool:
        """Take one evdev event; True when it completes Down + Select."""
        if event_type == 0x01:  # EV_KEY: 1 press, 2 repeat, 0 release
            if code == BTN_SELECT:
                self.select = value != 0
            elif code == BTN_DPAD_DOWN:
                self.down = value != 0
            else:
                return False
        elif event_type == 0x03 and code == ABS_HAT0Y:  # EV_ABS
            self.down = value > 0
        else:
            return False
        if self.down and self.select:
            self.down = self.select = False
            return True
        return False


class KillComboMonitor:
    """Watches every controller for Down + Select while a game runs."""

    def __init__(self, on_kill_combo: Callable[[], None]):
        self._on_kill_combo = on_kill_combo
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._devices: list = []
        self._states: dict[str, ComboState] = {}

    def start(self) -> bool:
        if not EVDEV_AVAILABLE:
            return False
        if self._thread and self._thread.is_alive():
            return True
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=1.0)
            self._thread = None
        self._close_all()

    def _close_all(self):
        for device in self._devices:
            try:
                device.close()
            except Exception:
                pass
        self._devices = []
        self._states = {}

    def _loop(self):
        from select import select
        last_scan = 0.0
        while not self._stop_event.is_set():
            if time.monotonic() - last_scan > RESCAN_INTERVAL:
                last_scan = time.monotonic()
                for device in find_controllers({device.path for device in self._devices}):
                    self._devices.append(device)
                    self._states[device.path] = ComboState()
            if not self._devices:
                self._stop_event.wait(DEVICE_RETRY_DELAY)
                continue
            try:
                readable, _, _ = select(self._devices, [], [], POLL_TIMEOUT)
                for device in readable:
                    try:
                        for event in device.read():
                            if self._states[device.path].handle(event.type, event.code, event.value):
                                self._fire()
                    except (OSError, IOError):  # Disconnected
                        try:
                            device.close()
                        except Exception:
                            pass
                        self._devices.remove(device)
                        self._states.pop(device.path, None)
            except (ValueError, OSError):
                self._close_all()
            except Exception:
                time.sleep(POLL_TIMEOUT)

    def _fire(self):
        try:
            self._on_kill_combo()
        except Exception:
            pass
