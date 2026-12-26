#!/usr/bin/python
"""Start + Select on any controller closes the window in front, as Alt+F4 does, but never the Digital Play
Interface (close_window.js, a KWin script run once per press).

The one combo that closes a game, whatever started it, RetroArch's included: its own
input_quit_gamepad_combo, which adds up all the controllers' buttons, is off on the PCs
(config/app/RetroArch/pc-settings.cfg; the Android devices keep it).
Read from every joystick's evdev node, which the session's user may read (uaccess), whatever else has
the controller open (the game, SDL, Proton): only read, never grabbed. Each controller on its own: one
player's Start and another's Select don't add up. Which of a controller's buttons are its Start and Select
is SDL's to say, as for the games: its mapping of that controller (SDL's own list and the session's
SDL_GAMECONTROLLERCONFIG_FILE) names them by SDL's numbers of the evdev buttons (a HORIPAD's − and + are
BTN_TL2 and BTN_TR2); a controller SDL has no mapping for, by BTN_SELECT and BTN_START. SDL only reads
what the controllers are here (HIDAPI off: it never talks to one), it doesn't read their buttons.
A controller connected is watched as udev makes its node readable (inotify on /dev/input).
The Steam Deck's own controls are left to x86-64-setup-steam-button (config/host/deck/steam_button.py),
which reads its hidraw and runs `x86-64-setup-controller-close close`: its evdev node goes silent once a
program opens its hidraw. Read its log with journalctl --user -t x86-64-setup-controller-close.
"""

import ctypes
import os
from pathlib import Path
import re
import select
import struct
import subprocess
import time

INPUT = Path("/sys/class/input")
DEV_INPUT = "/dev/input"
EVENT = struct.Struct("llHHi")  # struct input_event: time (2 longs), type, code, value
EV_KEY = 0x01
BTN_SELECT = 0x13A
BTN_START = 0x13B
BTN_JOYSTICK = 0x120  # SDL numbers the buttons from this one up, then those below it
KEY_MAX = 0x2FF
DECK_CONTROLLER = ("28de", "1205")  # Valve's Steam Deck controller: the Deck's watcher reads it
QUIET_SECONDS = 2  # After a close, nothing for this long: one press closes one window
CLOSE_SCRIPT = "/usr/local/lib/x86-64-setup/controller_close_window.js"  # close_window.js
SCRIPT_NAME = "x86-64-setup-controller-close"
SCRIPTING = ["busctl", "--user", "call", "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting"]
SDL_INIT_GAMEPAD = 0x2000
IN_CREATE, IN_ATTRIB = 0x100, 0x004  # A node made, its permissions set (udev's uaccess)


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


def buttons(capabilities: str) -> list[int]:
    """A device's buttons (its sysfs capabilities/key: words, the highest first), in SDL's order."""
    bits = 0
    for word in capabilities.split():
        bits = (bits << 64) | int(word, 16)
    keys = [code for code in range(KEY_MAX) if bits >> code & 1]
    return [code for code in keys if code >= BTN_JOYSTICK] + [code for code in keys if code < BTN_JOYSTICK]


def combo_codes(mapping: str | None, device_buttons: list[int]) -> tuple[int, int]:
    """The evdev codes of a controller's Select and Start, from SDL's mapping of it ("back:b8,start:b9")."""
    found = dict(re.findall(r"(?:^|,)(back|start):b(\d+)", mapping or ""))
    codes = []
    for name, default in (("back", BTN_SELECT), ("start", BTN_START)):
        index = int(found[name]) if name in found else -1
        codes.append(device_buttons[index] if 0 <= index < len(device_buttons) else default)
    return codes[0], codes[1]


def sdl_mappings() -> dict[str, str]:
    """SDL's mapping of each controller connected, by its evdev node. HIDAPI off: SDL reads only evdev
    (as the sandboxed games do), it never opens a hidraw nor sends a controller anything."""
    os.environ["SDL_JOYSTICK_HIDAPI"] = "0"
    try:
        sdl = ctypes.CDLL("libSDL3.so.0")
    except OSError as error:
        print(f"No SDL: {error}", flush=True)
        return {}
    sdl.SDL_InitSubSystem.restype = ctypes.c_bool
    sdl.SDL_GetJoysticks.restype = ctypes.POINTER(ctypes.c_uint32)
    sdl.SDL_GetJoystickPathForID.restype = ctypes.c_char_p
    sdl.SDL_GetGamepadMappingForID.restype = ctypes.c_void_p
    if not sdl.SDL_InitSubSystem(SDL_INIT_GAMEPAD):
        return {}
    mappings = {}
    try:
        count = ctypes.c_int()
        ids = sdl.SDL_GetJoysticks(ctypes.byref(count))
        for i in range(count.value if ids else 0):
            path = sdl.SDL_GetJoystickPathForID(ids[i])
            mapping = sdl.SDL_GetGamepadMappingForID(ids[i])
            if path and mapping:
                mappings[path.decode()] = ctypes.string_at(mapping).decode(errors="replace")
                sdl.SDL_free(ctypes.c_void_p(mapping))
        if ids:
            sdl.SDL_free(ids)
    finally:
        sdl.SDL_QuitSubSystem(SDL_INIT_GAMEPAD)
    return mappings


class Combo:
    """One controller's Start and Select (their evdev codes: combo_codes)."""

    def __init__(self, select_code: int = BTN_SELECT, start_code: int = BTN_START):
        self.select_code, self.start_code = select_code, start_code
        self.start = self.select = False

    def press(self, event_type: int, code: int, value: int) -> bool:
        """Take one event; True when it completes Start + Select (a new press, not a key repeat)."""
        if event_type != EV_KEY or code not in (self.start_code, self.select_code):
            return False
        if code == self.start_code:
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


def watch_nodes() -> int:
    """An inotify descriptor, readable when a node in /dev/input is made or gets its permissions."""
    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
    if fd < 0 or libc.inotify_add_watch(fd, DEV_INPUT.encode(), IN_CREATE | IN_ATTRIB) < 0:
        raise OSError(ctypes.get_errno(), f"inotify on {DEV_INPUT}")
    return fd


def open_new(devices: dict[int, tuple[str, Combo]]) -> None:
    """Watch the joysticks not watched yet, each with its own Start and Select."""
    open_paths = {path for path, _ in devices.values()}
    new = [path for path in joysticks() if path not in open_paths]
    if not new:
        return
    mappings = sdl_mappings()
    for path in new:
        try:
            capabilities = (INPUT / Path(path).name / "device/capabilities/key").read_text()
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            continue  # Not readable yet: udev's permissions come with an IN_ATTRIB
        select_code, start_code = combo_codes(mappings.get(path), buttons(capabilities))
        devices[fd] = (path, Combo(select_code, start_code))
        print(f"Watching {path}: Select {select_code:#x}, Start {start_code:#x}", flush=True)


def main() -> None:
    devices: dict[int, tuple[str, Combo]] = {}  # fd -> (path, its combo)
    nodes = watch_nodes()
    open_new(devices)
    quiet_until = 0.0
    while True:
        ready, _, _ = select.select([nodes, *devices], [], [])
        for fd in ready:
            if fd == nodes:
                while True:  # Drain it: what changed is read from sysfs
                    try:
                        if not os.read(nodes, 4096):
                            break
                    except BlockingIOError:
                        break
                open_new(devices)
                continue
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
