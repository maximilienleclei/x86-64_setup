"""Controller kill combo monitor (L3+R3+L2+R2)."""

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

BTN_THUMBL = 0x13d  # L3
BTN_THUMBR = 0x13e  # R3
BTN_TL2 = 0x138     # L2 button
BTN_TR2 = 0x139     # R2 button
ABS_Z = 0x02        # L2 axis
ABS_RZ = 0x05       # R2 axis
TRIGGER_THRESHOLD = 230  # out of 0-255 range; ~90% pressed
POLL_TIMEOUT = 0.5
DEVICE_RETRY_DELAY = 2.0


def find_controllers() -> list:
    if not EVDEV_AVAILABLE:
        return []
    controllers = []
    for event_file in Path("/dev/input").glob("event*"):
        try:
            device = evdev.InputDevice(str(event_file))
            caps = device.capabilities()
            if ecodes.EV_KEY in caps:
                keys = caps[ecodes.EV_KEY]
                if BTN_THUMBL in keys or BTN_THUMBR in keys:
                    controllers.append(device)
                    continue
            if ecodes.EV_ABS in caps:
                abs_caps = caps[ecodes.EV_ABS]
                abs_codes = [a[0] if isinstance(a, tuple) else a for a in abs_caps]
                if (ABS_Z in abs_codes or ABS_RZ in abs_codes) and 0x00 in abs_codes:
                    controllers.append(device)
        except (PermissionError, OSError):
            continue
    return controllers


class KillComboMonitor:
    """Monitors for L3+R3+L2+R2 kill combo."""

    def __init__(self, on_kill_combo: Callable[[], None]):
        self._on_kill_combo = on_kill_combo
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._devices: list = []
        self._l3 = self._r3 = self._l2 = self._r2 = False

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
        for device in self._devices:
            try:
                device.close()
            except Exception:
                pass
        self._devices = []

    def _reset(self):
        self._l3 = self._r3 = self._l2 = self._r2 = False

    def _loop(self):
        while not self._stop_event.is_set():
            if not self._devices:
                self._devices = find_controllers()
                if not self._devices:
                    time.sleep(DEVICE_RETRY_DELAY)
                    continue

            try:
                from select import select
                readable, _, _ = select(self._devices, [], [], POLL_TIMEOUT)
                for device in readable:
                    try:
                        for event in device.read():
                            self._handle(event)
                    except (OSError, IOError):
                        try:
                            device.close()
                        except Exception:
                            pass
                        self._devices.remove(device)
                        self._reset()
            except (ValueError, OSError):
                self._devices = []
                self._reset()
            except Exception:
                time.sleep(POLL_TIMEOUT)

    def _handle(self, event):
        if not EVDEV_AVAILABLE:
            return
        if event.type == ecodes.EV_KEY:
            pressed = event.value != 0  # 1=press, 2=repeat; 0=release
            if event.code == BTN_THUMBL:
                self._l3 = pressed
            elif event.code == BTN_THUMBR:
                self._r3 = pressed
            elif event.code == BTN_TL2:
                self._l2 = pressed
            elif event.code == BTN_TR2:
                self._r2 = pressed
            self._check()
        elif event.type == ecodes.EV_ABS:
            if event.code == ABS_Z:
                self._l2 = event.value > TRIGGER_THRESHOLD
            elif event.code == ABS_RZ:
                self._r2 = event.value > TRIGGER_THRESHOLD
            self._check()

    def _check(self):
        if self._l3 and self._r3 and self._l2 and self._r2:
            self._reset()
            try:
                self._on_kill_combo()
            except Exception:
                pass
