#!/usr/bin/python
"""The players' controllers as a Windows game's, in the players' order: one virtual pad each, as Steam Input makes
them (config/app/Proton/Proton.sh starts it for a game it runs, and shows the game these pads only).

Wine lists a game's controllers in the order of their device names (its XInput slots, DirectInput's and
Windows.Gaming.Input's lists): the controllers' vendor and product ids, not the order they come in. A Steam Input
pad (vendor 28de, product 11ff) named "Microsoft X-Box 360 pad N" is Wine's controller N, so pads 0, 1, ... made
in the players' order keep it in every game, and each is an Xbox 360 controller to the game, whatever the one in
the player's hands (Proton.sh has Wine give it the Xbox 360's ids).

x86-64-setup-player-pads [--reversed] <pid> <event device>...: the players' controllers (their event devices, P1's
first: the Digital Play Interface's X86_64_SETUP_CONTROLLERS); --reversed: P1's pad is the last one (a game that
numbers its players the other way round from Wine's list: the Digital Play Interface's play/rewired.py). Prints each pad's event device, one a line, once udev has made
them (the game's sandbox shows it those), then passes each controller's buttons, sticks and triggers to its pad,
as SDL maps them (the community's database too: SDL_GAMECONTROLLERCONFIG_FILE), and the game's rumble back. Ends,
its pads with it, when the process <pid> does (the game's sandbox). A player's controller that goes away leaves
its pad, idle: the next controller that connects takes the first such pad.
"""

import ctypes
import fcntl
import os
import select
import struct
import subprocess
import sys
import threading
from pathlib import Path

UINPUT = "/dev/uinput"
NAME = "Microsoft X-Box 360 pad {}"  # Wine reads the pad's number from its name (winebus, bus_udev.c)
VENDOR, PRODUCT, BUS_USB = 0x28DE, 0x11FF, 0x03  # Steam Input's
EFFECTS = 16  # Rumble effects a game may upload to a pad at once

EVENT = struct.Struct("llHHi")  # struct input_event: time (2 longs), type, code, value
EV_SYN, EV_KEY, EV_ABS, EV_FF, EV_UINPUT = 0x00, 0x01, 0x03, 0x15, 0x0101
SYN_REPORT = 0
FF_RUMBLE = 0x50
UI_FF_UPLOAD, UI_FF_ERASE = 1, 2
BTN_A, BTN_B, BTN_X, BTN_Y = 0x130, 0x131, 0x133, 0x134
BTN_TL, BTN_TR, BTN_SELECT, BTN_START, BTN_MODE, BTN_THUMBL, BTN_THUMBR = 0x136, 0x137, 0x13A, 0x13B, 0x13C, 0x13D, 0x13E
ABS_X, ABS_Y, ABS_Z, ABS_RX, ABS_RY, ABS_RZ, ABS_HAT0X, ABS_HAT0Y = 0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x10, 0x11
# The xpad driver's layout (an Xbox 360 controller's), which Wine takes for a gamepad's: (code, minimum, maximum)
AXES = ((ABS_X, -32768, 32767), (ABS_Y, -32768, 32767), (ABS_Z, 0, 255),
        (ABS_RX, -32768, 32767), (ABS_RY, -32768, 32767), (ABS_RZ, 0, 255),
        (ABS_HAT0X, -1, 1), (ABS_HAT0Y, -1, 1))

# SDL's (SDL_gamecontroller.h)
SDL_INIT_JOYSTICK, SDL_INIT_GAMECONTROLLER, SDL_INIT_EVENTS = 0x200, 0x2000, 0x4000
SDL_QUIT, SDL_USEREVENT = 0x100, 0x8000
SDL_CONTROLLERAXISMOTION, SDL_CONTROLLERBUTTONDOWN, SDL_CONTROLLERBUTTONUP = 0x650, 0x651, 0x652
SDL_CONTROLLERDEVICEADDED, SDL_CONTROLLERDEVICEREMOVED = 0x653, 0x654
LEFTX, LEFTY, RIGHTX, RIGHTY, TRIGGERLEFT, TRIGGERRIGHT = range(6)  # SDL_GameControllerAxis
# SDL_GameControllerButton: the pad's key; the d-pad's buttons are its hat
BUTTONS = {0: BTN_A, 1: BTN_B, 2: BTN_X, 3: BTN_Y, 4: BTN_SELECT, 5: BTN_MODE, 6: BTN_START,
           7: BTN_THUMBL, 8: BTN_THUMBR, 9: BTN_TL, 10: BTN_TR}
DPAD = {11: (ABS_HAT0Y, -1), 12: (ABS_HAT0Y, 1), 13: (ABS_HAT0X, -1), 14: (ABS_HAT0X, 1)}  # Up, down, left, right
STICKS = {LEFTX: ABS_X, LEFTY: ABS_Y, RIGHTX: ABS_RX, RIGHTY: ABS_RY}
TRIGGERS = {TRIGGERLEFT: ABS_Z, TRIGGERRIGHT: ABS_RZ}

# ioctl numbers (linux/uinput.h)
UI_SET_EVBIT, UI_SET_KEYBIT, UI_SET_ABSBIT, UI_SET_FFBIT = 0x40045564, 0x40045565, 0x40045567, 0x4004556B
UI_DEV_CREATE, UI_DEV_DESTROY = 0x5501, 0x5502
UI_DEV_SETUP, UI_ABS_SETUP = 0x405C5503, 0x401C5504
SETUP = struct.Struct("HHHH80sI")  # struct uinput_setup: input_id, name, ff_effects_max
ABS_SETUP = struct.Struct("H2xiiiiii")  # struct uinput_abs_setup: code, input_absinfo
# struct uinput_ff_upload: request_id, retval, the effect (struct ff_effect, 48 bytes), the one it replaces
FF_UPLOAD = struct.Struct("Ii48s48s")
FF_ERASE = struct.Struct("IiI")  # struct uinput_ff_erase: request_id, retval, effect_id
EFFECT = struct.Struct("Hh2x4xH2x2xHH")  # struct ff_effect: type, id, (direction, trigger,) replay.length, (delay,
#                                          the union's alignment,) its rumble's strong and weak magnitudes
UI_BEGIN_FF_UPLOAD, UI_END_FF_UPLOAD = 0xC0000000 | FF_UPLOAD.size << 16 | 0x55C8, 0x40000000 | FF_UPLOAD.size << 16 | 0x55C9
UI_BEGIN_FF_ERASE, UI_END_FF_ERASE = 0xC0000000 | FF_ERASE.size << 16 | 0x55CA, 0x40000000 | FF_ERASE.size << 16 | 0x55CB


def ui_get_sysname(length: int) -> int:
    return 0x80000000 | length << 16 | ord("U") << 8 | 44


def trigger(value: int) -> int:
    """An SDL trigger (0 to 32767) as the pad's (0 to 255)."""
    return max(0, min(255, (value * 255 + 16383) // 32767))


def translate(kind: int, control: int, value: int) -> tuple[int, int, int] | None:
    """The pad's event (type, code, value) for an SDL controller's (an axis or a button, its value); None: none."""
    if kind == SDL_CONTROLLERAXISMOTION:
        if control in STICKS:
            return EV_ABS, STICKS[control], value
        if control in TRIGGERS:
            return EV_ABS, TRIGGERS[control], trigger(value)
        return None
    if control in BUTTONS:
        return EV_KEY, BUTTONS[control], value
    return None


def hat(held: set[int], axis: int) -> int:
    """The hat's position along one axis from the d-pad buttons held (both ways at once: centred)."""
    ways = [way for button, (its_axis, way) in DPAD.items() if its_axis == axis and button in held]
    return sum(ways)


def effect(data: bytes) -> tuple[int, int, int, int, int]:
    """(type, id, length in ms, strong, weak magnitude) of a struct ff_effect."""
    return EFFECT.unpack_from(data)


class Pad:
    """One player's pad, made with uinput."""

    def __init__(self, number: int):
        self.number = number
        self.fd = os.open(UINPUT, os.O_RDWR | os.O_NONBLOCK)
        self.effects: dict[int, tuple[int, int, int]] = {}  # The game's rumble effects: id -> (length, strong, weak)
        self.held: set[int] = set()  # The d-pad's buttons held
        try:
            fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
            for key in BUTTONS.values():
                fcntl.ioctl(self.fd, UI_SET_KEYBIT, key)
            fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_ABS)
            for code, low, high in AXES:
                fcntl.ioctl(self.fd, UI_SET_ABSBIT, code)
                fuzz, flat = (16, 128) if high > 255 else (0, 0)
                fcntl.ioctl(self.fd, UI_ABS_SETUP, ABS_SETUP.pack(code, 0, low, high, fuzz, flat, 0))
            fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_FF)
            fcntl.ioctl(self.fd, UI_SET_FFBIT, FF_RUMBLE)
            name = NAME.format(number).encode()
            fcntl.ioctl(self.fd, UI_DEV_SETUP, SETUP.pack(BUS_USB, VENDOR, PRODUCT, 1, name, EFFECTS))
            fcntl.ioctl(self.fd, UI_DEV_CREATE)
            sysname = fcntl.ioctl(self.fd, ui_get_sysname(64), bytes(64)).split(b"\0")[0].decode()  # "input83"
            self.event = next(p.name for p in (Path("/sys/devices/virtual/input") / sysname).glob("event*"))
        except (OSError, StopIteration):
            os.close(self.fd)
            raise

    def send(self, events: list[tuple[int, int, int]]):
        out = b"".join(EVENT.pack(0, 0, kind, code, value) for kind, code, value in events)
        try:
            os.write(self.fd, out + EVENT.pack(0, 0, EV_SYN, SYN_REPORT, 0))
        except OSError:
            pass

    def press(self, kind: int, control: int, value: int):
        """An SDL controller's axis or button, passed on."""
        if kind != SDL_CONTROLLERAXISMOTION and control in DPAD:
            (self.held.add if value else self.held.discard)(control)
            axis = DPAD[control][0]
            self.send([(EV_ABS, axis, hat(self.held, axis))])
        elif event := translate(kind, control, value):
            self.send([event])

    def release(self):
        """Everything let go (its controller gone)."""
        self.held.clear()
        self.send([(EV_KEY, key, 0) for key in BUTTONS.values()] + [(EV_ABS, code, 0) for code, _, _ in AXES])

    def rumble_requests(self) -> list[tuple[int, int, int] | None]:
        """What the game asked of the pad since: (length, strong, weak) to rumble, None to stop."""
        asked = []
        while True:
            try:
                data = os.read(self.fd, EVENT.size * 16)
            except (BlockingIOError, OSError):
                return asked
            if not data:
                return asked
            for offset in range(0, len(data) - EVENT.size + 1, EVENT.size):
                _, _, kind, code, value = EVENT.unpack_from(data, offset)
                if kind == EV_UINPUT and code == UI_FF_UPLOAD:
                    request = bytearray(FF_UPLOAD.pack(value, 0, bytes(48), bytes(48)))
                    fcntl.ioctl(self.fd, UI_BEGIN_FF_UPLOAD, request)
                    request_id, _, uploaded, old = FF_UPLOAD.unpack(request)
                    effect_type, effect_id, length, strong, weak = effect(uploaded)
                    if effect_type == FF_RUMBLE:
                        self.effects[effect_id] = (length, strong, weak)
                    fcntl.ioctl(self.fd, UI_END_FF_UPLOAD, FF_UPLOAD.pack(request_id, 0, uploaded, old))
                elif kind == EV_UINPUT and code == UI_FF_ERASE:
                    request = bytearray(FF_ERASE.pack(value, 0, 0))
                    fcntl.ioctl(self.fd, UI_BEGIN_FF_ERASE, request)
                    request_id, _, effect_id = FF_ERASE.unpack(request)
                    self.effects.pop(effect_id, None)
                    fcntl.ioctl(self.fd, UI_END_FF_ERASE, FF_ERASE.pack(request_id, 0, effect_id))
                elif kind == EV_FF and code in self.effects:
                    asked.append(self.effects[code] if value else None)

    def close(self):
        try:
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        except OSError:
            pass
        os.close(self.fd)


class Players:
    """Which SDL controller is whose pad: the players' (by their event devices), then whoever comes."""

    def __init__(self, devices: list[str]):
        self.devices = devices  # The pads' controllers' event devices, by pad
        self.controller: list[int | None] = [None] * len(devices)  # The SDL instance on each pad
        self.left: list[bool] = [False] * len(devices)  # A pad whose controller went away

    def connect(self, instance: int, device: str) -> int | None:
        """A controller came (its SDL instance, its event device): its pad, if it gets one."""
        if instance in self.controller:
            return None
        for pad, its_device in enumerate(self.devices):
            if its_device == device and self.controller[pad] is None:
                return self._take(pad, instance, device)
        for pad, left in enumerate(self.left):
            if left and self.controller[pad] is None:
                return self._take(pad, instance, device)
        return None

    def _take(self, pad: int, instance: int, device: str) -> int:
        self.controller[pad], self.devices[pad], self.left[pad] = instance, device, False
        return pad

    def disconnect(self, instance: int) -> int | None:
        """A controller gone: the pad it leaves."""
        if instance not in self.controller:
            return None
        pad = self.controller.index(instance)
        self.controller[pad], self.left[pad] = None, True
        return pad

    def pad_of(self, instance: int) -> int | None:
        return self.controller.index(instance) if instance in self.controller else None


class SDL:
    """The few SDL functions it takes (the system's SDL 2 API: sdl2-compat)."""

    def __init__(self):
        # Its own event device paths (not the raw HID ones: the players' are event devices); never its own pads
        os.environ["SDL_JOYSTICK_HIDAPI"] = "0"
        os.environ["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"] = "1"
        os.environ["SDL_GAMECONTROLLER_IGNORE_DEVICES"] = f"0x{VENDOR:04x}/0x{PRODUCT:04x}"
        lib = ctypes.CDLL("libSDL2-2.0.so.0")
        lib.SDL_JoystickPathForIndex.restype = ctypes.c_char_p
        lib.SDL_GameControllerOpen.restype = ctypes.c_void_p
        lib.SDL_GameControllerGetJoystick.restype = ctypes.c_void_p
        lib.SDL_GameControllerGetJoystick.argtypes = [ctypes.c_void_p]
        lib.SDL_JoystickInstanceID.argtypes = [ctypes.c_void_p]
        lib.SDL_GameControllerClose.argtypes = [ctypes.c_void_p]
        lib.SDL_GameControllerRumble.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_uint16, ctypes.c_uint32]
        lib.SDL_GetError.restype = ctypes.c_char_p
        if lib.SDL_Init(SDL_INIT_JOYSTICK | SDL_INIT_GAMECONTROLLER | SDL_INIT_EVENTS) != 0:
            raise OSError(f"SDL: {lib.SDL_GetError().decode(errors='replace')}")
        self.lib = lib
        self.wake_type = lib.SDL_RegisterEvents(1)
        self.opened: dict[int, int] = {}  # SDL instance -> its SDL_GameController

    def open(self, index: int) -> tuple[int, str] | None:
        """The controller at that index opened: (its instance, its device); None if it can't be."""
        device = (self.lib.SDL_JoystickPathForIndex(index) or b"").decode(errors="replace")
        controller = self.lib.SDL_GameControllerOpen(index)
        if not controller:
            return None
        instance = self.lib.SDL_JoystickInstanceID(self.lib.SDL_GameControllerGetJoystick(controller))
        self.opened[instance] = controller
        return instance, device

    def close(self, instance: int):
        if instance in self.opened:
            self.lib.SDL_GameControllerClose(self.opened.pop(instance))

    def rumble(self, instance: int, strong: int, weak: int, length: int):
        if instance in self.opened:
            self.lib.SDL_GameControllerRumble(self.opened[instance], strong, weak, length or 0xFFFF)

    def wait(self) -> tuple[int, int, int, int]:
        """The next event: (type, which, control, value)."""
        event = ctypes.create_string_buffer(64)  # (SDL_Event: 56 bytes)
        if not self.lib.SDL_WaitEvent(event):
            return SDL_QUIT, 0, 0, 0
        kind, _timestamp, which, control = struct.unpack_from("IIiB", event.raw)
        value = struct.unpack_from("h", event.raw, 16)[0] if kind == SDL_CONTROLLERAXISMOTION else event.raw[13]
        return kind, which, control, value

    def wake(self):
        """SDL's wait ended from another thread (SDL_PushEvent may be called from any)."""
        event = ctypes.create_string_buffer(struct.pack("I", self.wake_type), 64)
        self.lib.SDL_PushEvent(event)


def make_pads(count: int) -> list[Pad]:
    pads = []
    try:
        for number in range(count):
            pads.append(Pad(number))
    except OSError:
        for pad in pads:
            pad.close()
        raise
    # Their device files' permissions are udev's (Steam's rules: config/base.toml's steam-devices)
    subprocess.run(["udevadm", "settle", "--timeout=5"], check=False)
    return pads


def watch(pads: list[Pad], pidfd: int, sdl: SDL, asked: list, lock: threading.Lock):
    """The pads' rumble requests and the game's end, handed to SDL's thread."""
    by_fd = {pad.fd: pad for pad in pads}
    while True:
        ready, _, _ = select.select([pidfd, *by_fd], [], [])
        with lock:
            if pidfd in ready:
                asked.append(None)
            for fd in ready:
                if fd in by_fd:
                    asked.extend((by_fd[fd].number, request) for request in by_fd[fd].rumble_requests())
        sdl.wake()
        if pidfd in ready:
            return


def main():
    arguments = sys.argv[1:]
    reverse = arguments[:1] == ["--reversed"]
    arguments = arguments[1:] if reverse else arguments
    if len(arguments) < 2:
        print("Usage: x86-64-setup-player-pads [--reversed] <pid> <event device>...", file=sys.stderr)
        sys.exit(2)
    pidfd = os.pidfd_open(int(arguments[0]))
    players = Players(arguments[1:][::-1] if reverse else arguments[1:])
    sdl = SDL()
    pads = make_pads(len(players.devices))
    for pad in pads:
        print(f"/dev/input/{pad.event}")
    sys.stdout.flush()
    os.close(1)  # Its reader (Proton.sh) goes on
    asked: list = []
    lock = threading.Lock()
    threading.Thread(target=watch, args=(pads, pidfd, sdl, asked, lock), daemon=True).start()
    while True:
        kind, which, control, value = sdl.wait()
        if kind == SDL_CONTROLLERDEVICEADDED:
            opened = sdl.open(which)
            if opened and (pad := players.connect(*opened)) is not None:
                print(f"Pad {pad}: {opened[1]}", file=sys.stderr, flush=True)
            elif opened:
                sdl.close(opened[0])
        elif kind == SDL_CONTROLLERDEVICEREMOVED:
            if (pad := players.disconnect(which)) is not None:
                pads[pad].release()
                print(f"Pad {pad}'s controller gone", file=sys.stderr, flush=True)
            sdl.close(which)
        elif kind in (SDL_CONTROLLERAXISMOTION, SDL_CONTROLLERBUTTONDOWN, SDL_CONTROLLERBUTTONUP):
            if (pad := players.pad_of(which)) is not None:
                pads[pad].press(kind, control, value)
        elif kind == sdl.wake_type:
            with lock:
                requests, asked[:] = list(asked), []
            if None in requests:
                break
            for number, request in requests:
                instance = players.controller[number]
                if instance is not None:
                    length, strong, weak = request or (0, 0, 0)
                    sdl.rumble(instance, strong, weak, length if request else 0)
        elif kind == SDL_QUIT:
            break
    for pad in pads:
        pad.close()


if __name__ == "__main__":
    main()
