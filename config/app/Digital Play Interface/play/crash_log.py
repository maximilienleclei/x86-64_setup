"""Why a Windows game closed right after starting, out of what Proton printed (log_files.game_log()), and what may be
worth a try. Until a game has worked here, it's started with LOGGED: errors, and which files it loads; that costs
nothing to notice."""

import logging
import re
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("play.crash_log")

# What Proton prints (its own defaults: nothing)
LOGGED = {"WINEDEBUG": "-all,err+all,+loaddll", "DXVK_LOG_LEVEL": "warn", "DXVK_LOG_PATH": "none", "VKD3D_DEBUG": "err"}
READ = 4_000_000  # Characters of the log's end
GUESSES = 3

_LOADED = re.compile(r'loaddll:build_module Loaded L"([^"]+)" at ([0-9A-F]+): (\w+)')
_MISSING = re.compile(r'import_dll Library (\S+) \(which is needed by L"([^"]+)"\) not found')
_CRASH = re.compile(r"^wine: Unhandled |^Unhandled exception: ", re.M)
_CODE = re.compile(r"^wine: Unhandled exception 0x([0-9a-f]{8})", re.M)
_FRAME = re.compile(r"^(?:=>| +)\d+ 0x[0-9a-f]+ in ([\w.+-]+)", re.M)
_NO_GRAPHICS = re.compile(r"Failed to create Vulkan instance|Failed to initialize DXVK|DxvkAdapter: Failed to create device"
                          r"|No adapters found|Failed to create D3D12 device|VK_ERROR_(INITIALIZATION_FAILED|INCOMPATIBLE_DRIVER)")
_NO_MEMORY = re.compile(r"VK_ERROR_OUT_OF_(DEVICE|HOST)_MEMORY|DxvkMemoryAllocator: Memory allocation failed")
_LOST = re.compile(r"VK_ERROR_DEVICE_LOST|DXGI_ERROR_DEVICE_(REMOVED|HUNG)|[Dd]evice lost")
_ANTI_CHEAT = re.compile(r"easyanticheat|beclient|beservice|eaanticheat|\bvgk\b|xigncode|nprotect", re.I)
_VISUAL_C = re.compile(r"^(mfc|msvc[pr]|vcruntime|concrt|vcomp|atl)\d", re.I)
_DIRECTX = re.compile(r"^(d3dx|d3dcompiler|xinput|x3daudio|xaudio|xapofx|xactengine)", re.I)
# What a crash happened in (the files of the first frames that aren't Windows' plumbing)
_PLUMBING = re.compile(r"^(ntdll|kernel32|kernelbase|ucrtbase|msvcrt|msvcp\d*|vcruntime\d*\w*|user32|win32u|combase)$", re.I)
_PARTS = (
    ("graphics", re.compile(r"^(d3d|dxgi|dxcore|ddraw|wined3d|winevulkan|vulkan|opengl32|nvapi|nvwgf|amdxc|sl\.|nvngx)", re.I)),
    ("video", re.compile(r"^(mf|quartz|winegstreamer|winedmo|wmv|wmasf|msmpeg|bink|qasf|evr|devenum)", re.I)),
    ("sound", re.compile(r"^(xaudio|x3daudio|mmdevapi|dsound|winmm|winepulse|winealsa|fmod|aksound|xactengine)", re.I)),
    ("Steam", re.compile(r"^(steam_api|steamclient|gameoverlay|lsteamclient|tier0)", re.I)),
    (".NET", re.compile(r"^(mscoree|libmono|clr|coreclr|mscorwks)", re.I)),
)
_ILLEGAL, _STACK, _DOTNET = "c000001d", "c00000fd", "e0434352"


@dataclass(frozen=True)
class Diagnosis:
    why: str                       # One or two sentences for the player
    guesses: tuple[str, ...] = ()  # Options of play/proton_options.py worth a try, the likeliest first


def _files(text: str) -> list[tuple[str, int, bool]]:
    """(name, address, the game's own) of the files loaded, but those of Proton's own helper (xalia)."""
    found = []
    for path, address, _ in _LOADED.findall(text):
        path = path.replace("\\\\", "\\").lower()
        if path.startswith("x:\\version\\"):
            continue
        found.append((path.rsplit("\\", 1)[-1], int(address, 16), not re.match(r"c:\\windows\\|x:\\", path)))
    return found


def _guesses(files: list[tuple[str, int, bool]], part: str | None) -> list[str]:
    """What most often helps games of this kind."""
    names = {name for name, _, _ in files}
    unreal = any(own and name.endswith("-shipping.exe") for name, _, own in files)
    d3d12 = "d3d12.dll" in names or "d3d12core.dll" in names
    older = bool(names & {"d3d11.dll", "d3d10.dll", "d3d10core.dll", "d3d9.dll", "d3d8.dll", "ddraw.dll"})
    out = []
    if d3d12:
        if unreal:
            out.append("-dx11")
        elif "unityplayer.dll" in names:
            out.append("-force-d3d11")
        out.append("VKD3D_CONFIG=nodxr")
    elif "unityplayer.dll" in names:
        out.append("-force-vulkan")
    if older and not d3d12:
        out.append("PROTON_USE_WINED3D=1")
    if _is_32_bit(files):
        out.append("PROTON_USE_WOW64=1")
    if part in (None, "sound"):
        out.append("PROTON_NO_FSYNC=1")
    return out


def _is_32_bit(files: list[tuple[str, int, bool]]) -> bool:
    """Its Direct3D (or any Windows file it loaded last) is below 4 GB."""
    graphics = [address for name, address, own in files if not own and _PARTS[0][1].match(name)]
    return bool(graphics) and max(graphics) < 0x1_0000_0000


def _missing(text: str) -> str | None:
    names = list(dict.fromkeys(name for name, by in _MISSING.findall(text)
                               if not re.match(r"[cC]:\\\\windows|[xX]:\\\\", by)))
    if not names or "loader_init Importing dlls for" not in text:
        return None
    what = names[0] if len(names) == 1 else f"{', '.join(names[:3])}"
    if any(_VISUAL_C.match(n) for n in names):
        return f"It needs a part of Windows that isn't there: {what} (Microsoft Visual C++)."
    if any(_DIRECTX.match(n) for n in names):
        return f"It needs a part of Windows that isn't there: {what} (DirectX)."
    return f"It needs a file that isn't there: {what}. The game may not be complete."


def diagnose(text: str) -> Diagnosis:
    text = text[-READ:]
    files = _files(text)
    names = {name for name, _, _ in files}
    if missing := _missing(text):
        return Diagnosis(missing)
    if "No space left on device" in text:
        return Diagnosis("The disk is full.")
    if re.search(r"run_process Failed to create process", text):
        return Diagnosis("Windows couldn't start the game's program: it's missing, damaged, or not a Windows program.")
    if not any(own for _, _, own in files):
        if "Traceback (most recent call last)" in text or not files:
            return Diagnosis("Proton itself didn't start, the game never ran.")
    cheat = next((name for name in names if _ANTI_CHEAT.search(name)), None)
    if cheat:
        return Diagnosis("It uses anti-cheat software, which often refuses to run here.")
    if _NO_MEMORY.search(text):
        return Diagnosis("The graphics card ran out of memory. Close other programs, or lower the game's settings.",
                         tuple(_guesses(files, "graphics")[:GUESSES]))
    if _LOST.search(text):
        return Diagnosis("The graphics card stopped answering while the game was drawing.", tuple(_guesses(files, "graphics")[:GUESSES]))
    crashed = _CRASH.search(text)
    if not crashed and _NO_GRAPHICS.search(text):
        return Diagnosis("The graphics didn't start.", tuple(_guesses(files, "graphics")[:GUESSES]))
    if not crashed:
        wants = " Games do that when they need Steam or the internet: try it with the Wi-Fi button on." \
            if any(re.match(r"steam_api|eossdk|galaxy", name) for name in names) else ""
        return Diagnosis(f"It closed by itself, without an error.{wants}", tuple(_guesses(files, None)[:GUESSES]))
    code = _CODE.search(text)
    if code and code[1] == _ILLEGAL:
        return Diagnosis("It crashed on an instruction this processor doesn't have.")
    frames = [f for f in _FRAME.findall(text[crashed.start():]) if not _PLUMBING.match(f)][:3]
    part = next((part for frame in frames for part, files_of in _PARTS if files_of.match(frame)), None)
    if part is None and code and code[1] == _DOTNET:
        part = ".NET"
    where = f"in its {part}" if part in ("graphics", "video", "sound") else f"in {part}" if part else "in its own code"
    return Diagnosis(f"It crashed, {where}.", tuple(_guesses(files, part)[:GUESSES]))


def out_of_memory(text: str) -> bool:
    """DXVK or VKD3D-Proton said the graphics card's memory ran out (play/vram.py)."""
    return bool(_NO_MEMORY.search(text))


def examine(path: Path) -> Diagnosis | None:
    """The game's log. A copy stays beside it (<title>.failed.log): the next start writes a new one."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        path.with_suffix(".failed.log").write_text(text[-READ:], encoding="utf-8")
    except OSError as e:
        log.warning(f"No log of the failed start ({e})")
        return None
    found = diagnose(text)
    log.info(f"{path.stem} failed: {found}")
    return found
