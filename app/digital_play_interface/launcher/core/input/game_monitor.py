"""Background monitor for game kill combo using evdev.

Monitors controller input even when another application has focus.
Detects L3+R3+L2+R2 combo to kill the running game.
"""

import logging
import os
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal

log = logging.getLogger("launcher.game_monitor")

# Try to import evdev
try:
    import evdev
    from evdev import ecodes
    EVDEV_AVAILABLE = True
except ImportError:
    EVDEV_AVAILABLE = False
    log.warning("evdev not installed. Kill combo disabled. Install with: pip install evdev")


# Button codes for the kill combo
# L3 = left stick click, R3 = right stick click
BTN_THUMBL = 0x13d  # ecodes.BTN_THUMBL
BTN_THUMBR = 0x13e  # ecodes.BTN_THUMBR
# L2/R2 as buttons (some controllers)
BTN_TL2 = 0x138  # ecodes.BTN_TL2
BTN_TR2 = 0x139  # ecodes.BTN_TR2
# L2/R2 as axes (most modern controllers)
ABS_Z = 0x02   # ecodes.ABS_Z - left trigger
ABS_RZ = 0x05  # ecodes.ABS_RZ - right trigger
# Trigger threshold (0-255 range typically, use 90%)
TRIGGER_THRESHOLD = 230


def find_game_controllers() -> list:
    """Find all game controller devices."""
    if not EVDEV_AVAILABLE:
        return []

    controllers = []
    devices_path = Path("/dev/input")

    for event_file in devices_path.glob("event*"):
        try:
            device = evdev.InputDevice(str(event_file))
            caps = device.capabilities()

            # Check if device has gamepad-like capabilities
            # Must have buttons including thumbsticks
            if ecodes.EV_KEY in caps:
                keys = caps[ecodes.EV_KEY]
                # Check for thumbstick buttons (L3/R3)
                if BTN_THUMBL in keys or BTN_THUMBR in keys:
                    controllers.append(device)
                    log.debug(f"Found controller: {device.name} at {device.path}")
                    continue

            # Some controllers only expose through EV_ABS
            if ecodes.EV_ABS in caps:
                abs_caps = caps[ecodes.EV_ABS]
                abs_codes = [a[0] if isinstance(a, tuple) else a for a in abs_caps]
                # Check for triggers
                if ABS_Z in abs_codes or ABS_RZ in abs_codes:
                    # Also check for stick axes to confirm it's a gamepad
                    if 0x00 in abs_codes and 0x01 in abs_codes:  # ABS_X, ABS_Y
                        controllers.append(device)
                        log.debug(f"Found controller (abs): {device.name} at {device.path}")

        except (PermissionError, OSError) as e:
            log.debug(f"Cannot access {event_file}: {e}")
            continue

    return controllers


class GameMonitor(QObject):
    """Monitors for the kill combo (L3+R3+L2+R2) while games are running.

    This runs in a background thread and reads evdev events even when
    another application (the game) has focus.

    Signals:
        kill_combo_detected(): Emitted when L3+R3+L2+R2 are all pressed.
    """

    kill_combo_detected = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread = None
        self._running = False
        self._devices = []

        # Button/axis states
        self._l3_pressed = False
        self._r3_pressed = False
        self._l2_pressed = False
        self._r2_pressed = False

    def start(self):
        """Start monitoring for the kill combo."""
        if not EVDEV_AVAILABLE:
            log.warning("Cannot start game monitor: evdev not available")
            return False

        if self._thread and self._thread.is_alive():
            return True

        self._running = True
        self._thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._thread.start()
        log.info("Game monitor started")
        return True

    def stop(self):
        """Stop monitoring."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=1.0)
            self._thread = None

        # Close devices
        for device in self._devices:
            try:
                device.close()
            except Exception:
                pass
        self._devices = []
        log.info("Game monitor stopped")

    def _reset_states(self):
        """Reset all button states."""
        self._l3_pressed = False
        self._r3_pressed = False
        self._l2_pressed = False
        self._r2_pressed = False

    def _monitor_loop(self):
        """Main monitoring loop running in background thread."""
        log.debug("Monitor loop starting")

        while self._running:
            # Find controllers if we don't have any
            if not self._devices:
                self._devices = find_game_controllers()
                if not self._devices:
                    # No controllers found, wait and retry
                    time.sleep(2.0)
                    continue
                log.info(f"Monitoring {len(self._devices)} controller(s)")

            # Use select to wait for events from any device
            try:
                readable_devices = []
                try:
                    from select import select
                    readable, _, _ = select(self._devices, [], [], 0.5)
                    readable_devices = readable
                except (ValueError, OSError):
                    # Device was closed or removed
                    self._devices = []
                    self._reset_states()
                    continue

                for device in readable_devices:
                    try:
                        for event in device.read():
                            self._handle_event(event)
                    except (OSError, IOError):
                        # Device disconnected
                        log.debug(f"Device disconnected: {device.name}")
                        try:
                            device.close()
                        except Exception:
                            pass
                        self._devices.remove(device)
                        self._reset_states()

            except Exception as e:
                log.debug(f"Monitor loop error: {e}")
                time.sleep(0.5)

        log.debug("Monitor loop exiting")

    def _handle_event(self, event):
        """Handle an evdev input event."""
        if event.type == ecodes.EV_KEY:
            pressed = event.value == 1  # 1 = pressed, 0 = released

            if event.code == BTN_THUMBL:
                self._l3_pressed = pressed
            elif event.code == BTN_THUMBR:
                self._r3_pressed = pressed
            elif event.code == BTN_TL2:
                self._l2_pressed = pressed
            elif event.code == BTN_TR2:
                self._r2_pressed = pressed

            self._check_combo()

        elif event.type == ecodes.EV_ABS:
            # Handle analog triggers
            if event.code == ABS_Z:
                self._l2_pressed = event.value > TRIGGER_THRESHOLD
            elif event.code == ABS_RZ:
                self._r2_pressed = event.value > TRIGGER_THRESHOLD

            self._check_combo()

    def _check_combo(self):
        """Check if the kill combo is active."""
        if self._l3_pressed and self._r3_pressed and self._l2_pressed and self._r2_pressed:
            log.info("Kill combo detected (L3+R3+L2+R2)")
            # Reset states to prevent repeated triggers
            self._reset_states()
            # Emit signal (thread-safe via Qt's queued connection)
            self.kill_combo_detected.emit()
