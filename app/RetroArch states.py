#!/usr/bin/python
"""Check which synced RetroArch save states this computer's cores load.

Usage: x86-64-setup-retroarch-check-states [<core name> ...]

Every state in Proton Drive's RetroArch/states (the one the Android devices
share through Syncthing) is loaded into this computer's core of the same name
(/usr/lib/libretro), with the game it belongs to and the core options the
Android devices share (RetroArch/config/<core>/<core>.opt). The core's own
answer, "loaded" or "refused", is reported per state, with the device that last
saved it when the desktop's Syncthing knows. A state a core refuses here was
made by a core built from other code, or on another kind of processor
(the TV's 32-bit cores, say), for which the core keeps a different format.

Each state is tried in its own process, in a sandbox without network and with
the files read-only: a core that crashes costs only that line. Cores that need
the GPU (Dolphin, Mupen64Plus-Next) and a game that isn't on this computer or
needs a BIOS it lacks are reported as "not checked". "refused" from a core
running in software here while RetroArch runs it on the GPU (Beetle PSX HW)
may come from that difference.
"""

import ctypes
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree
import zlib
from pathlib import Path

HOME = Path("/home/max")
DATA = HOME / "cloud/Proton Drive/consume/play/digital/app/RetroArch"
CORES = Path("/usr/lib/libretro")
# The folders RetroArch's sandbox shows it (app/RetroArch.sh's content_paths)
CONTENT = (
    HOME / "cloud/Proton Drive/consume/play/digital/content",
    HOME / "mnt/SD_512GB",
    HOME / "consume#play#digital#content",
    HOME / "mnt/SATA_HDD_8000GB/play#digital#content",
)
SYSTEM = HOME / "app/RetroArch/.config/retroarch/system"
SYNCTHING = HOME / "app/Syncthing/config.xml"
DEVICES = HOME / "cloud/Proton Drive/produce/x86-64_setup/secrets/syncthing_devices.json"
FOLDER_ID = "consume#play#digital#app#RetroArch"  # Its Syncthing folder: RetroArch's whole folder
TIMEOUT = 60  # Seconds per state
_STATE = re.compile(r"^(?P<game>.+)\.state(?:\d+|\.auto)?$")


# --- In the sandbox: one core, one game, one state --------------------------

class _SystemInfo(ctypes.Structure):
    _fields_ = [("library_name", ctypes.c_char_p), ("library_version", ctypes.c_char_p),
                ("valid_extensions", ctypes.c_char_p), ("need_fullpath", ctypes.c_bool),
                ("block_extract", ctypes.c_bool)]


class _GameInfo(ctypes.Structure):
    _fields_ = [("path", ctypes.c_char_p), ("data", ctypes.c_void_p),
                ("size", ctypes.c_size_t), ("meta", ctypes.c_char_p)]


class _Variable(ctypes.Structure):
    _fields_ = [("key", ctypes.c_char_p), ("value", ctypes.c_char_p)]


_ENVIRONMENT = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_uint, ctypes.c_void_p)
_VIDEO = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_size_t)
_SAMPLE = ctypes.CFUNCTYPE(None, ctypes.c_int16, ctypes.c_int16)
_SAMPLES = ctypes.CFUNCTYPE(ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t)
_POLL = ctypes.CFUNCTYPE(None)
_INPUT = ctypes.CFUNCTYPE(ctypes.c_int16, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint)
# RETRO_ENVIRONMENT_* numbers (libretro.h)
_GET_CAN_DUPE, _GET_SYSTEM_DIRECTORY, _SET_PIXEL_FORMAT = 3, 9, 10
_SET_HW_RENDER, _GET_VARIABLE, _GET_SAVE_DIRECTORY = 14, 15, 31


def state_data(raw: bytes) -> bytes:
    """The core's own data in a RetroArch state file (compressed or not)."""
    if raw.startswith(b"#RZIPv"):  # Chunks of zlib data after a 20-byte header
        total, position, data = int.from_bytes(raw[12:20], "little"), 20, bytearray()
        while len(data) < total:
            size = int.from_bytes(raw[position:position + 4], "little")
            data += zlib.decompress(raw[position + 4:position + 4 + size])
            position += 4 + size
        raw = bytes(data)
    if raw.startswith(b"RASTATE"):  # Blocks: a 4-byte name, a 4-byte size, data padded to 8
        position = 8
        while position + 8 <= len(raw):
            name, size = raw[position:position + 4], int.from_bytes(raw[position + 4:position + 8], "little")
            if name == b"MEM ":
                return raw[position + 8:position + 8 + size]
            position += 8 + (size + 7) // 8 * 8
        raise ValueError("no MEM block")
    return raw


def _options(path: str) -> dict[bytes, bytes]:
    options = {}
    if path and Path(path).is_file():
        for line in Path(path).read_text(errors="replace").splitlines():
            key, _, value = line.partition("=")
            if value:
                options[key.strip().encode()] = value.strip().strip('"').encode()
    return options


def check_one(core: str, game: str, state: str, options: str) -> dict:
    """Load ``state`` into ``core`` running ``game``: what the core says."""
    saves = tempfile.mkdtemp()  # In the sandbox's own /tmp: the core's saves go nowhere
    library = ctypes.CDLL(core)
    keep = []  # ctypes objects the core may still point to
    wants_gpu = []
    values = _options(options)
    system, save = ctypes.c_char_p(str(SYSTEM).encode()), ctypes.c_char_p(saves.encode())

    def environment(command, data):
        command &= 0xFFFF
        if command == _GET_SYSTEM_DIRECTORY:
            ctypes.cast(data, ctypes.POINTER(ctypes.c_char_p))[0] = system.value
        elif command == _GET_SAVE_DIRECTORY:
            ctypes.cast(data, ctypes.POINTER(ctypes.c_char_p))[0] = save.value
        elif command == _GET_VARIABLE:
            variable = ctypes.cast(data, ctypes.POINTER(_Variable))[0]
            value = values.get(variable.key or b"")
            if value is None:
                return False
            buffer = ctypes.create_string_buffer(value)
            keep.append(buffer)
            variable.value = ctypes.cast(buffer, ctypes.c_char_p)
        elif command == _GET_CAN_DUPE:
            ctypes.cast(data, ctypes.POINTER(ctypes.c_bool))[0] = True
        elif command == _SET_HW_RENDER:
            # Told now: a core may crash without one rather than say so.
            wants_gpu.append(True)
            print(json.dumps({"result": "not checked: needs a GPU"}), flush=True)
            return False
        elif command != _SET_PIXEL_FORMAT:
            return False
        return True

    callbacks = [_ENVIRONMENT(environment), _VIDEO(lambda *a: None), _SAMPLE(lambda *a: None),
                 _SAMPLES(lambda data, frames: frames), _POLL(lambda: None), _INPUT(lambda *a: 0)]
    # RetroArch's order: some cores (Mesen) set up what the other callbacks use in retro_init.
    library.retro_set_environment(callbacks[0])
    library.retro_init()
    library.retro_set_video_refresh(callbacks[1])
    library.retro_set_audio_sample(callbacks[2])
    library.retro_set_audio_sample_batch(callbacks[3])
    library.retro_set_input_poll(callbacks[4])
    library.retro_set_input_state(callbacks[5])
    info = _SystemInfo()
    library.retro_get_system_info(ctypes.byref(info))
    content = Path(game).read_bytes() if not info.need_fullpath else b""
    buffer = ctypes.create_string_buffer(content, len(content))
    game_info = _GameInfo(game.encode(), ctypes.cast(buffer, ctypes.c_void_p) if content else None, len(content), None)
    library.retro_load_game.restype = ctypes.c_bool
    if not library.retro_load_game(ctypes.byref(game_info)):
        return {"result": "not checked: needs a GPU" if wants_gpu else "not checked: the game did not load"}
    data = state_data(Path(state).read_bytes())
    library.retro_unserialize.restype = ctypes.c_bool
    library.retro_unserialize.argtypes = (ctypes.c_char_p, ctypes.c_size_t)
    loaded = library.retro_unserialize(data, len(data))
    if not loaded:  # Some cores take a state only once a frame has run
        library.retro_run()
        loaded = library.retro_unserialize(data, len(data))
    if loaded:  # And it must still run from there
        for _ in range(10):
            library.retro_run()
    if not loaded and wants_gpu:  # Its software fallback may keep another format
        return {"result": "not checked: refused without a GPU"}
    return {"result": "loaded" if loaded else "refused"}


# --- Outside: find the states, their games and cores; report ---------------

def _normal(name: str) -> str:
    """A game's name as RetroArch's and the file system's spellings agree on."""
    return re.sub(r"[:∶_/]", "_", name).casefold()


def _games() -> dict[str, list[Path]]:
    games: dict[str, list[Path]] = {}
    for root in CONTENT:
        for directory, _, files in os.walk(root):
            for file in files:
                path = Path(directory) / file
                games.setdefault(_normal(path.stem), []).append(path)
    return games


def _core_names() -> dict[str, Path]:
    """Core name (its states' folder) -> its library, asked of each core in the sandbox."""
    names = {}
    for library in sorted(CORES.glob("*_libretro.so")):
        result = _sandboxed(["--name", str(library)])
        if result.get("name"):
            names[result["name"]] = library
            names.setdefault(result["name"] + ":extensions", result["extensions"])
    return names


def _sandboxed(arguments: list[str]) -> dict:
    command = [
        "bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
        "--unshare-all", "--die-with-parent", "--new-session",
        sys.executable, "-I", str(Path(__file__).resolve()), *arguments,
    ]
    try:
        run = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return {"result": "not checked: timed out"}
    for line in reversed(run.stdout.splitlines()):
        if line.startswith("{"):
            return json.loads(line)
    if run.returncode < 0 or run.returncode > 128:
        return {"result": f"not checked: the core crashed ({signal.Signals(abs(run.returncode) % 128).name})"}
    return {"result": f"not checked: the core failed (exit {run.returncode})"}


def _last_saved_by() -> dict[str, str]:
    """State path (relative) -> device that last saved it, from the desktop's Syncthing."""
    try:
        key = ElementTree.parse(SYNCTHING).findtext("gui/apikey") or ""
        names = {device_id[:7]: name for name, device_id in json.loads(DEVICES.read_text()).items()}
    except (OSError, ValueError, ElementTree.ParseError):
        return {}

    def get(path: str) -> dict:
        request = urllib.request.Request(f"http://127.0.0.1:8384/rest/{path}", headers={"X-API-Key": key})
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)

    try:
        names.setdefault(get("system/status")["myID"][:7], "this computer")
    except (OSError, ValueError, KeyError):
        return {}
    devices = {}
    for state in DATA.glob("states/*/*"):
        relative = str(state.relative_to(DATA / "states"))
        query = urllib.parse.urlencode({"folder": FOLDER_ID, "file": f"states/{relative}"})
        try:
            by = get(f"db/file?{query}")["global"]["modifiedBy"][:7]
        except (OSError, ValueError, KeyError):
            continue
        devices[relative] = names.get(by, by)
    return devices


def main(only: list[str]) -> None:
    cores, games, saved_by = _core_names(), _games(), _last_saved_by()
    rows = []
    for folder in sorted(path for path in (DATA / "states").iterdir() if path.is_dir()):
        if folder.name.startswith(".") or (only and folder.name not in only):
            continue
        library = cores.get(folder.name)
        extensions = set((cores.get(folder.name + ":extensions") or "").split("|"))
        for state in sorted(folder.iterdir()):
            match = _STATE.match(state.name)
            if not match or not state.is_file():
                continue
            relative = f"{folder.name}/{state.name}"
            candidates = [game for game in games.get(_normal(match["game"]), [])
                          if game.suffix[1:].casefold() in extensions]
            if library is None:
                result = "not checked: no such core here"
            elif not candidates:
                result = "not checked: game not found"
            else:  # Two systems can have a game of that name: the first that takes the state
                options = DATA / "config" / folder.name / f"{folder.name}.opt"
                for game in candidates:
                    result = _sandboxed(["--check", str(library), str(game), str(state),
                                         str(options)])["result"]
                    if result == "loaded":
                        break
            rows.append((folder.name, state.name, saved_by.get(relative, "?"), result))
            print(f"{folder.name:18} {state.name[:44]:44} {saved_by.get(relative, '?'):14} {result}", flush=True)
    counts: dict[str, int] = {}
    for *_, result in rows:
        counts[result] = counts.get(result, 0) + 1
    print("\n" + ", ".join(f"{count} {result}" for result, count in sorted(counts.items())))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--check"]:
        print(json.dumps(check_one(*sys.argv[2:6])), flush=True)
    elif sys.argv[1:2] == ["--name"]:
        info = _SystemInfo()
        ctypes.CDLL(sys.argv[2]).retro_get_system_info(ctypes.byref(info))
        print(json.dumps({"name": (info.library_name or b"").decode(),
                          "extensions": (info.valid_extensions or b"").decode().casefold()}), flush=True)
    else:
        main(sys.argv[1:])
