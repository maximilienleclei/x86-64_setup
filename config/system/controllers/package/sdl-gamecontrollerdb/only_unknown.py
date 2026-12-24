"""The community database's Linux mappings of the controllers SDL itself doesn't know.

    python3 -I only_unknown.py gamecontrollerdb.txt out.txt

SDL_GAMECONTROLLERCONFIG_FILE's mappings come before SDL's own, and the database's are sometimes
older than them: its Steam Controller still has the d-pad of an earlier kernel's hid-steam, where
SDL's has it right. Only a controller SDL has no mapping for keeps the database's (a HORIPAD for
Nintendo Switch, which SDL otherwise guesses from the order of its buttons).
"""

import ctypes
import os
import sys

# Asked of SDL's own list only
os.environ.pop("SDL_GAMECONTROLLERCONFIG", None)
os.environ.pop("SDL_GAMECONTROLLERCONFIG_FILE", None)
os.environ["SDL_JOYSTICK_DISABLE_UDEV"] = "1"  # (No controller is opened: none is looked for)

SDL_INIT_GAMECONTROLLER = 0x2000


class GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_uint8 * 16)]


def known(sdl, guid: str) -> bool:
    found = sdl.SDL_GameControllerMappingForGUID(sdl.SDL_JoystickGetGUIDFromString(guid.encode()))
    if found:
        sdl.SDL_free(found)
    return bool(found)


def main(source: str, target: str) -> None:
    sdl = ctypes.CDLL("libSDL2-2.0.so.0")
    sdl.SDL_JoystickGetGUIDFromString.restype = GUID
    sdl.SDL_JoystickGetGUIDFromString.argtypes = [ctypes.c_char_p]
    sdl.SDL_GameControllerMappingForGUID.restype = ctypes.c_void_p
    sdl.SDL_GameControllerMappingForGUID.argtypes = [GUID]
    sdl.SDL_free.argtypes = [ctypes.c_void_p]
    if sdl.SDL_Init(SDL_INIT_GAMECONTROLLER) != 0:
        sys.exit("SDL could not start its game controller list")
    kept = dropped = 0
    with open(source, encoding="utf-8") as lines, open(target, "w", encoding="utf-8") as out:
        out.write("# The community's SDL_GameControllerDB, its Linux controllers SDL itself has no mapping for\n")
        for line in lines:
            if not line.strip() or line.startswith("#") or "platform:Linux," not in line:
                continue
            if known(sdl, line.split(",", 1)[0]):
                dropped += 1
                continue
            out.write(line)
            kept += 1
    sdl.SDL_Quit()
    if kept < 100:  # (SDL knowing all of them: it didn't read its list)
        sys.exit(f"Only {kept} controllers kept, {dropped} known to SDL")
    print(f"{kept} controllers kept, {dropped} known to SDL itself")


if __name__ == "__main__":
    main(*sys.argv[1:])
