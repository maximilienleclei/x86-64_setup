"""The player order, passed on to the games: the interface's P1, P2, ... (ui/widget/controller_bar.py) as theirs.

A game reads controllers through SDL (the emulators, and Wine's own driver under Proton: x86-64_setup's
config/app/Proton/Proton.sh), and SDL, scanning /dev/input itself, takes them in the order of their device numbers.
So each game's sandbox shows it the controllers renumbered in the players' order (x86-64_setup's
config/app/lib/sandbox.sh, sandbox_input_binds): the launch is given their devices, P1's first, in CONTROLLERS_ENV.

A controller's device, as SDL names it (gamepad.GamepadReader): its event device (/dev/input/eventN), or, for one it
reads through its HID driver (a PlayStation or Switch controller), the raw HID device (/dev/hidrawN), whose gamepad
event device is found under it in /sys.
"""

import os
from pathlib import Path

CONTROLLERS_ENV = "X86_64_SETUP_CONTROLLERS"  # Their event devices, P1's first, ":" between
SYS = Path("/sys")

BTN_JOYSTICK = range(0x120, 0x130)
BTN_GAMEPAD = range(0x130, 0x140)


def _has_key(capabilities: str, code: int) -> bool:
    """Whether a device's key capabilities (sysfs: hex words, the most significant first) hold this key."""
    words = capabilities.split()
    index, bit = divmod(code, 64)
    if index >= len(words):
        return False
    return bool(int(words[len(words) - 1 - index], 16) >> bit & 1)


def is_gamepad(event: str, sys_root: Path = SYS) -> bool:
    """An event device with a gamepad's or a joystick's buttons ("event7")."""
    try:
        keys = (sys_root / "class/input" / event / "device/capabilities/key").read_text()
    except OSError:
        return False
    return any(_has_key(keys, code) for code in (*BTN_GAMEPAD, *BTN_JOYSTICK))


def gamepad_device(path: str, sys_root: Path = SYS) -> str | None:
    """The event device a game reads a controller through, from SDL's name for it; None: none found."""
    name = os.path.basename(path)
    if name.startswith("event"):
        return path
    if not name.startswith("hidraw"):
        return None
    found = sorted((sys_root / "class/hidraw" / name / "device").glob("input/input*/event*"),
                   key=lambda p: int(p.name.removeprefix("event")))
    return next((f"/dev/input/{e.name}" for e in found if is_gamepad(e.name, sys_root)), None)


def environment(paths: list[str], sys_root: Path = SYS) -> dict[str, str]:
    """The variable a launch gets: the controllers' event devices in the players' order (none found: left out)."""
    devices = [d for d in (gamepad_device(p, sys_root) for p in paths) if d]
    return {CONTROLLERS_ENV: ":".join(devices)} if devices else {}
