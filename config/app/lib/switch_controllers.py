#!/usr/bin/python3
"""Every controller connected a player of Eden's or Lichii's (the Switch's), by the Xbox layout's letters.

    switch-controllers eden|lichii <its qt-config.ini> -- <emulator> <arguments>...

Run in the emulator's sandbox (config/app/lib/standalone_emulator.sh), where the controllers are numbered in the
players' order (sandbox.sh, sandbox_input_binds), just before the emulator. Neither binds a controller by itself
(Lichii only when there is exactly one, by Nintendo's layout): each player's bindings are written in its
qt-config.ini's [Controls], then the emulator is started in this process's place.

A binding names a controller's own button, hat or axis (as SDL numbers it: SDL's game controller mapping, the
community database's included, gives which is which), its GUID (SDL's, its name's checksum zeroed) and its port
(its place among the controllers with that GUID, in SDL's order). The emulator's SDL reads them; this one is the
system's SDL3, set up as the emulator sets up its own (Eden: SDL2 2.32 without its Steam Controller driver, which
SDL3 has on by default; Lichii: SDL3), so the numbers match.

Switch A is the bottom face button, B the right one, X the left one and Y the top one, as an Xbox controller's
letters (RetroArch's Nintendo games are played so too: config/app/RetroArch/shared/remaps/); ZL and ZR the
triggers; SL and SR (a Joy-Con held sideways) the shoulders; + and - Start and Back; Home and Capture the guide
and share buttons. The players without a controller are left unplugged. With none connected nothing is written.

Also, every time: stopping the game never asks "are you sure?" (UI_SETTINGS): a game closed from a controller
(Start + Select: x86-64_setup's controller_close) would otherwise wait for a mouse click on that question.
"""

import ctypes
import os
import sys
from pathlib import Path

PLAYERS = 8  # The Switch's
SDL_INIT_GAMEPAD = 0x2000
# SDL_GamepadBindingType
BINDTYPE_BUTTON, BINDTYPE_AXIS, BINDTYPE_HAT = 1, 2, 3
# SDL_GamepadButton
SOUTH, EAST, WEST, NORTH, BACK, GUIDE, START, LEFT_STICK, RIGHT_STICK, LEFT_SHOULDER, RIGHT_SHOULDER, \
    DPAD_UP, DPAD_DOWN, DPAD_LEFT, DPAD_RIGHT, MISC1 = range(16)
# SDL_GamepadAxis
LEFTX, LEFTY, RIGHTX, RIGHTY, LEFT_TRIGGER, RIGHT_TRIGGER = range(6)

# The SDL hints each emulator sets before SDL_Init (those that change which controllers there are and how
# they're numbered)
_COMMON = {
    "SDL_JOYSTICK_RAWINPUT": "0",
    "SDL_JOYSTICK_HIDAPI_JOY_CONS": "0",
    "SDL_JOYSTICK_HIDAPI_SWITCH": "1",
    "SDL_JOYSTICK_HIDAPI_XBOX": "0",
    "SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS": "1",
}
HINTS = {
    "eden": {**_COMMON, "SDL_ACCELEROMETER_AS_JOYSTICK": "0", "SDL_JOYSTICK_HIDAPI_STEAM": "0"},
    "lichii": {**_COMMON, "SDL_JOYSTICK_HIDAPI_STEAM": "1", "SDL_JOYSTICK_ENHANCED_REPORTS": "1"},
}

# Switch button -> the SDL game controller button or axis it is (("axis", n) for an axis pressed as a button)
BUTTONS = {
    "button_a": SOUTH, "button_b": EAST, "button_x": WEST, "button_y": NORTH,
    "button_lstick": LEFT_STICK, "button_rstick": RIGHT_STICK,
    "button_l": LEFT_SHOULDER, "button_r": RIGHT_SHOULDER,
    "button_zl": ("axis", LEFT_TRIGGER), "button_zr": ("axis", RIGHT_TRIGGER),
    "button_plus": START, "button_minus": BACK,
    "button_dleft": DPAD_LEFT, "button_dup": DPAD_UP, "button_dright": DPAD_RIGHT, "button_ddown": DPAD_DOWN,
    "button_slleft": LEFT_SHOULDER, "button_srleft": RIGHT_SHOULDER,
    "button_slright": LEFT_SHOULDER, "button_srright": RIGHT_SHOULDER,
    "button_home": GUIDE, "button_screenshot": MISC1,
}
STICKS = {"lstick": (LEFTX, LEFTY), "rstick": (RIGHTX, RIGHTY)}
EMPTY = "[empty]"  # The emulator's word for nothing bound
HAT_DIRECTIONS = {1: "up", 2: "right", 4: "down", 8: "left"}
# [UI]: confirmStop 2, "Never ask" (Eden's ConfirmStop: Ask_Always, Ask_Based_On_Game, Ask_Never)
UI_SETTINGS = {"confirmStop\\default": "false", "confirmStop": "2"}


class _GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_uint8 * 16)]


class _Binding(ctypes.Structure):
    """SDL_GamepadBinding: the controller's own input (button, axis with its range, or hat with its direction)
    and the game controller's button or axis it is."""
    _fields_ = [("input_type", ctypes.c_int), ("input", ctypes.c_int * 3),
                ("output_type", ctypes.c_int), ("output", ctypes.c_int * 3)]


def input_param(binding: tuple, port: int, guid: str) -> str:
    """A controller's own input as the emulator writes it (its SDL driver's ParamPackage): ("button", n),
    ("hat", hat, mask) or ("axis", axis, low, high), pressed past half way towards high."""
    head = f"engine:sdl,port:{port},guid:{guid}"
    kind = binding[0]
    if kind == "button":
        return f"{head},button:{binding[1]}"
    if kind == "hat":
        return f"{head},hat:{binding[1]},direction:{HAT_DIRECTIONS.get(binding[2], 'up')}"
    _, axis, low, high = binding
    return f"{head},axis:{axis},threshold:0.5,invert:{'-' if high < low else '+'}"


def player_bindings(bindings: dict, port: int, guid: str) -> dict[str, str]:
    """One player's [Controls] values (without its player_N_ prefix) for a controller: bindings, its game
    controller's ("button", n) and ("axis", n) -> its own input (input_param's)."""
    values = {}
    for name, target in BUTTONS.items():
        key = target if isinstance(target, tuple) else ("button", target)
        found = bindings.get(key)
        values[name] = input_param(found, port, guid) if found else EMPTY
    for name, (x, y) in STICKS.items():
        bx, by = bindings.get(("axis", x)), bindings.get(("axis", y))
        if bx and by and bx[0] == by[0] == "axis":
            values[name] = (f"engine:sdl,port:{port},guid:{guid},axis_x:{bx[1]},axis_y:{by[1]},"
                            f"offset_x:0.000000,offset_y:0.000000,"
                            f"invert_x:{'-' if bx[3] < bx[2] else '+'},invert_y:{'-' if by[3] < by[2] else '+'}")
        else:
            values[name] = EMPTY
    values["motionleft"] = values["motionright"] = EMPTY
    return values


def controls(controllers: list[tuple[str, dict]]) -> dict[str, str]:
    """[Controls] keys -> values (as the file holds them, quoted when they have a comma) for these controllers
    (guid, bindings), P1's first: each a Pro Controller, the other players unplugged. A value is used only with
    its <key>\\default=false beside it."""
    keys, ports = {}, {}
    for n in range(PLAYERS):
        prefix = f"player_{n}_"
        if n >= len(controllers):
            keys[prefix + "connected"] = "false"
            continue
        guid, bindings = controllers[n]
        port = ports.get(guid, 0)
        ports[guid] = port + 1
        keys[prefix + "type"] = "0"  # A Pro Controller
        keys[prefix + "connected"] = "true"
        for name, value in player_bindings(bindings, port, guid).items():
            keys[prefix + name] = f'"{value}"' if "," in value else value
    out = {}
    for key, value in keys.items():
        out[key + "\\default"] = "false"
        out[key] = value
    return out


def update_ini(text: str, section: str, values: dict[str, str]) -> str:
    """text (an INI file) with these keys of section set: each in its place if there, else at the section's end
    (the section at the end if there's none); everything else as it was."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == f"[{section}]"), None)
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"[{section}]")
        start = len(lines) - 1
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("[")), len(lines))
    left = dict(values)
    for i in range(start + 1, end):
        key = lines[i].split("=", 1)[0]
        if "=" in lines[i] and key in left:
            lines[i] = f"{key}={left.pop(key)}"
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1  # (Before the blank line closing the section)
    lines[end:end] = [f"{key}={value}" for key, value in left.items()]
    return "\n".join(lines) + "\n"


def connected_controllers(emulator: str) -> list[tuple[str, dict]]:
    """(guid, bindings) of each controller SDL3 finds, in its order, set up as the emulator's SDL."""
    sdl = ctypes.CDLL("libSDL3.so.0")
    sdl.SDL_SetHint.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    for name, value in HINTS[emulator].items():
        # As the emulator's SDL_SetHint: a value in the environment wins over it (the emulator gets the same one)
        sdl.SDL_SetHint(name.encode(), os.environ.get(name, value).encode())
    sdl.SDL_GetGamepads.restype = ctypes.POINTER(ctypes.c_uint32)
    sdl.SDL_OpenGamepad.restype = ctypes.c_void_p
    sdl.SDL_GetGamepadJoystick.restype = ctypes.c_void_p
    sdl.SDL_GetGamepadJoystick.argtypes = [ctypes.c_void_p]
    sdl.SDL_GetJoystickGUID.restype = _GUID
    sdl.SDL_GetJoystickGUID.argtypes = [ctypes.c_void_p]
    sdl.SDL_GetGamepadBindings.restype = ctypes.POINTER(ctypes.POINTER(_Binding))
    sdl.SDL_GetGamepadBindings.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
    sdl.SDL_free.argtypes = [ctypes.c_void_p]
    if not sdl.SDL_Init(SDL_INIT_GAMEPAD):
        return []
    found = []
    count = ctypes.c_int()
    ids = sdl.SDL_GetGamepads(ctypes.byref(count))
    for k in range(count.value):
        pad = sdl.SDL_OpenGamepad(ids[k])
        if not pad:
            continue
        guid = bytearray(sdl.SDL_GetJoystickGUID(sdl.SDL_GetGamepadJoystick(pad)).data)
        guid[2] = guid[3] = 0  # Its name's checksum: the emulator leaves it out
        n = ctypes.c_int()
        listed = sdl.SDL_GetGamepadBindings(pad, ctypes.byref(n))
        bindings = {}
        for i in range(n.value):
            b = listed[i].contents
            target = ("button" if b.output_type == BINDTYPE_BUTTON else "axis", b.output[0])
            if b.input_type == BINDTYPE_BUTTON:
                bindings.setdefault(target, ("button", b.input[0]))
            elif b.input_type == BINDTYPE_HAT:
                bindings.setdefault(target, ("hat", b.input[0], b.input[1]))
            elif b.input_type == BINDTYPE_AXIS:
                bindings.setdefault(target, ("axis", b.input[0], b.input[1], b.input[2]))
        sdl.SDL_free(listed)
        found.append((guid.hex(), bindings))
    if ids:
        sdl.SDL_free(ids)
    sdl.SDL_Quit()
    return found


def main(argv: list[str]) -> None:
    emulator, config, separator, *command = argv
    if emulator not in HINTS or separator != "--" or not command:
        sys.exit("switch-controllers eden|lichii <qt-config.ini> -- <emulator> <arguments>...")
    try:
        found = connected_controllers(emulator)[:PLAYERS]
        path = Path(config)
        text = update_ini(path.read_text() if path.exists() else "", "UI", UI_SETTINGS)
        if found:
            text = update_ini(text, "Controls", controls(found))
            print(f"switch-controllers: {len(found)} controller(s) bound, P1 first", file=sys.stderr)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    except (OSError, ValueError) as error:  # The game starts anyway, with the bindings it had
        print(f"switch-controllers: {error}", file=sys.stderr)
    os.execv(command[0], command)


if __name__ == "__main__":
    main(sys.argv[1:])
