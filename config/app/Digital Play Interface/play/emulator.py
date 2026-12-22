"""Launching emulated games: RetroArch cores, else standalone emulators.

Which emulator runs a game is its games.tsv System column (Game.system). Every
system but Windows (Steam or not) is emulated: such games have no Setup, Play
runs them on the content found by play.scan. Emulators and cores are the ones
x86-64_setup installs (config/emulator.toml), started through its sandboxed
x86-64-setup-* wrappers when present (they expose the ROM folders read-only).
"""

import re
import shlex
import shutil
from dataclasses import dataclass
from pathlib import Path

from paths import DIGITAL

LIBRETRO_DIR = Path("/usr/lib/libretro")
NOT_EMULATED = {"Windows"}
WEB_BROWSER = "Web Browser"
# games.tsv System -> x86-64_setup's sandboxed app that is the game: it downloads and updates it itself,
# so the game has no folder in the library, and is there wherever the app is
NATIVE_APPS = {
    "Sober": "x86-64-setup-sober",  # Roblox
}

# games.tsv System -> libretro core (x86-64_setup: config/emulator.toml)
RETROARCH_CORES = {
    "MAME": "mame_libretro.so",  # Arcade
    "Mesen": "mesen_libretro.so",
    "Gearsystem": "gearsystem_libretro.so",
    "Genesis Plus GX": "genesis_plus_gx_libretro.so",
    "SameBoy": "sameboy_libretro.so",
    "Snes9x": "snes9x_libretro.so",
    "Beetle PCE Fast": "mednafen_pce_fast_libretro.so",
    "SwanStation": "swanstation_libretro.so",
    "Mupen64Plus-Next": "mupen64plus_next_libretro.so",
    "Flycast": "flycast_libretro.so",  # Dreamcast, and the arcade's NAOMI games
    "PCSX2": "pcsx2_libretro.so",  # ParaLLEl PS2 (its saves and settings folder name), formerly LRPS2
    "mGBA": "mgba_libretro.so",
    "Dolphin": "dolphin_libretro.so",
    "melonDS DS": "melondsds_libretro.so",
    "PPSSPP": "ppsspp_libretro.so",
    "Azahar": "azahar_libretro.so",
    "Cemu": "cemu_libretro.so",  # Wii U
    "RPCS3": "rpcs3_libretro.so",  # PS3
    "xemu": "xemu_libretro.so",  # Xbox
    "Xenia": "xenia_edge_libretro.so",  # Xbox 360 (Xenia Edge)
}


@dataclass(frozen=True)
class Standalone:
    wrapper: str        # x86-64_setup's sandboxed launcher
    binary: str         # Fallback without x86-64_setup
    args: str           # {content} is replaced by the quoted content path
    app: str = ""       # Its folder in Proton Drive's digital/app: its saves (x86-64_setup's
                        # wrapper binds them there: config/app/lib/standalone_emulator.sh, config/app/RetroArch/RetroArch.sh)


SHADPS4 = Standalone("x86-64-setup-shadps4", "shadps4-qtlauncher", "-g {content}", "ShadPS4")
SHARPEMU = Standalone("x86-64-setup-sharpemu", "sharpemu", "--window-mode=borderless {content}", "SharpEmu")

# Systems without a suitable RetroArch core (x86-64_setup: emulator.toml "packages").
# The PS4's (shadPS4): shadPS4, more compatible, plays unpacked games; a game that is only a
# .pkg (or .zar) plays on SharpEmu, which runs those as they are (PACKED).
STANDALONE = {
    "Eden": Standalone("x86-64-setup-eden", "eden", "-f -g {content}", "Eden"),
    "shadPS4": SHADPS4,
    "Lichii": Standalone("x86-64-setup-lichii", "lichii", "-f -g {content}", "Lichii"),
    "SharpEmu": SHARPEMU,
}
PACKED = {"shadPS4": SHARPEMU}  # System -> the emulator of its games that are a .pkg / .zar
_PACKED_EXTENSIONS = (".zar", ".pkg")
RETROARCH = Standalone("x86-64-setup-retroarch", "retroarch", "-f -L {core} {content}")

# Inside a game's folder, the file to load, best first (per system, else DEFAULT)
DEFAULT_EXTENSIONS = [".m3u", ".cue", ".chd", ".gdi", ".iso", ".ciso", ".rvz", ".wbfs",
                      ".gcm", ".cci", ".3ds", ".cia", ".xci", ".nsp", ".wux", ".wud", ".wua",
                      ".rpx", ".pbp", ".cso", ".zip", ".7z"]
SYSTEM_EXTENSIONS = {
    "Flycast": [".m3u", ".gdi", ".chd", ".cue", ".cdi"],
    # A computer of MAME's with its software, as a folder: its command file names the machine and the media
    # ("pdp1 -ptap1 spacewar.rim"), which sit beside it with the machine's ROMs. An arcade game is a .zip file.
    "MAME": [".cmd"],
}
_EXTRA_RE = re.compile(r"\[(update|dlc)\]", re.IGNORECASE)  # Switch updates/DLC next to the game
_DISC_RE = re.compile(r"\(Disc (\d+)\)", re.IGNORECASE)


def is_emulated(system: str) -> bool:
    """Every system but Windows (Web Browser games and NATIVE_APPS aren't emulated, but have no Setup either)."""
    return system not in NOT_EMULATED and system != WEB_BROWSER and system not in NATIVE_APPS


def native_app(system: str) -> str | None:
    """The app that is the game (NATIVE_APPS), None: not such a game, or its app isn't installed here."""
    return which_wrapper(NATIVE_APPS[system]) if system in NATIVE_APPS else None


def uses_setup(system: str) -> bool:
    """Only Windows games (Steam or not) are set up by hand."""
    return system in NOT_EMULATED


def which_wrapper(wrapper: str) -> str | None:
    """An x86-64_setup wrapper (x86-64-setup-<x>), or the same one under its name
    from before the repo's rename (arch-setup-<x>), on a machine not rebuilt
    since. (Drop the old name once every machine is rebuilt.)"""
    return shutil.which(wrapper) or shutil.which(wrapper.replace("x86-64-setup-", "arch-setup-", 1))


def _which(wrapper: str, binary: str) -> str | None:
    return which_wrapper(wrapper) or shutil.which(binary)


def unavailable_reason(system: str) -> str | None:
    """Why games of this system can't be launched here (None: they can)."""
    if system in RETROARCH_CORES:
        if not _which(RETROARCH.wrapper, RETROARCH.binary):
            return "RetroArch is not installed"
        if not (LIBRETRO_DIR / RETROARCH_CORES[system]).exists():
            return f"The {system} RetroArch core is not installed"
        return None
    if system in STANDALONE:
        emu = STANDALONE[system]
        return None if _which(emu.wrapper, emu.binary) else f"{system} is not installed"
    return f"No emulator for {system or 'this system'}"


def _disc_key(path: Path):
    m = _DISC_RE.search(path.name)
    return (int(m.group(1)) if m else 0, path.name.lower())


def _write_m3u(folder: Path, discs: list[Path]) -> Path | None:
    """A playlist of a multi-disc game's discs (RetroArch swaps discs from it),
    next to them, with relative paths (valid inside the sandbox too)."""
    m3u = folder / f"{folder.name}.m3u"
    text = "".join(f"{d.name}\n" for d in discs)
    try:
        if m3u.is_file() and m3u.read_text(encoding="utf-8") == text:
            return m3u  # Rewritten, it would be a change to sync (play.android_playlists asks often)
        m3u.write_text(text, encoding="utf-8")
        return m3u
    except OSError:
        return None


def content_path(system: str, path: str) -> str | None:
    """The file (or folder) to hand the emulator for a scanned game entry."""
    entry = Path(path)
    if not entry.is_dir():
        return path
    if system == "RPCS3":  # A disc dump folder: the core loads it by its PS3_DISC.SFB
        sfb = entry / "PS3_DISC.SFB"
        return str(sfb) if sfb.exists() else path
    if system in ("shadPS4", "SharpEmu"):  # An unpacked game's eboot.bin, else a .zar or a (fake) .pkg
        eboot = entry / "eboot.bin"
        if eboot.exists():
            return str(eboot)
        packed = sorted(f for f in entry.iterdir() if f.is_file() and f.suffix.lower() in _PACKED_EXTENSIONS)
        packed.sort(key=lambda f: f.suffix.lower() != ".zar")
        return str(packed[0]) if packed else None

    files = [f for f in entry.iterdir() if f.is_file() and not _EXTRA_RE.search(f.name)]
    for ext in SYSTEM_EXTENSIONS.get(system, DEFAULT_EXTENSIONS):
        matches = sorted((f for f in files if f.suffix.lower() == ext), key=_disc_key)
        if not matches:
            continue
        discs = [f for f in matches if _DISC_RE.search(f.name)]
        if len(discs) > 1 and system in RETROARCH_CORES:
            m3u = _write_m3u(entry, discs)
            if m3u:
                return str(m3u)
        return str(matches[0])
    return None


def emulator_of(system: str, content: str) -> Standalone:
    """The standalone emulator that plays a game of system from content (content_path())."""
    if system in PACKED and content.lower().endswith(_PACKED_EXTENSIONS):
        return PACKED[system]
    return STANDALONE[system]


def saves_folders(system: str) -> list[Path]:
    """Where the saves of a standalone emulator's games are in Proton Drive (every
    emulator the system's games can play on; none: not one)."""
    emulators = [STANDALONE[system], PACKED[system]] if system in PACKED else [STANDALONE.get(system)]
    return [DIGITAL / "app" / emu.app for emu in emulators if emu is not None and emu.app]


def command(system: str, locations: list[tuple[str, str]]) -> tuple[str | None, str | None]:
    """(shell command, None) to play a game found at locations [(platform, path)],
    or (None, reason) if it can't be."""
    reason = unavailable_reason(system)
    if reason:
        return None, reason
    for _, path in locations:
        content = content_path(system, path)
        if content is None:
            continue
        if system in RETROARCH_CORES:
            emu, core = RETROARCH, str(LIBRETRO_DIR / RETROARCH_CORES[system])
        else:
            emu, core = emulator_of(system, content), ""
        exe = _which(emu.wrapper, emu.binary)
        if exe is None:
            return None, f"{emu.app} is not installed"
        args = emu.args.format(content=shlex.quote(content), core=shlex.quote(core))
        return f"{shlex.quote(exe)} {args}", None
    return None, "No playable file found in the game's folder"


# --- Web Browser games: a tab in Brave ---


def is_web_game(game) -> bool:
    return game.system == WEB_BROWSER and game.source.startswith(("http://", "https://"))


def browser_command(url: str) -> list[str] | None:
    """Opens url in Brave: a new tab if it's running, else a new Brave. x86-64_setup's
    brave wrapper (/usr/local/bin/brave) shares one Chromium singleton socket
    between launches, so a second launch hands the URL to the running browser.
    Started as its own systemd user unit: the wrapper's bwrap --die-with-parent
    would otherwise close Brave along with the interface."""
    brave = shutil.which("brave")
    if brave is None:
        return None
    command = [brave, url]
    if shutil.which("systemd-run"):
        command = ["systemd-run", "--user", "--quiet", "--collect", *command]
    return command
