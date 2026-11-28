"""Read-only, per-ROM RetroArch save and state discovery (no Qt)."""

from dataclasses import dataclass
from pathlib import Path
import re
import unicodedata

from paths import RETROARCH_SAVES


@dataclass(frozen=True)
class SaveFile:
    path: Path
    modified: float
    label: str


_STATE = re.compile(r"^(.*)\.state(\d*|\.auto)(\.bak)?$", re.IGNORECASE)
_SAVE_EXTENSIONS = {".srm", ".sav", ".rtc", ".eep", ".fla", ".sra", ".mcr", ".ps2"}


def _key(name: str) -> str:
    # ROM filenames use a ratio colon where Windows forbids an ASCII colon.
    return unicodedata.normalize("NFKC", name).replace("∶", ":").casefold()


def find_saves(system: str, names: set[str], root: Path = RETROARCH_SAVES) -> list[SaveFile]:
    """Match exact ROM stems within its core; never count screenshots/configs.

    MAME NVRAM lives below mame/nvram/<romset>, rather than in a .srm.
    Shared memory cards and emulator-internal saves cannot safely be attributed
    to a title by filename and are left out.
    """
    names = {_key(name) for name in names}
    found = []
    for kind in ("saves", "states"):
        core_folder = {"Dolphin": "dolphin-emu", "PCSX2": "LRPS2"}.get(system, system)
        folder = root / kind / core_folder
        if not folder.exists():
            continue
        for path in folder.rglob("*"):
            if not path.is_file():
                continue
            label = None
            if kind == "states":
                match = _STATE.fullmatch(path.name)
                if match and _key(match[1]) in names:
                    slot = match[2]
                    label = "Auto state" if slot == ".auto" else f"State {slot or '0'}"
                    if match[3]:
                        label += " (bak)"
            elif path.suffix.lower() in _SAVE_EXTENSIONS and _key(path.stem) in names:
                label = "Save" if path.suffix.lower() != ".rtc" else "Save clock"
            elif system == "MAME":
                parts = path.relative_to(folder).parts
                if len(parts) >= 4 and parts[:2] == ("mame", "nvram") and _key(parts[2]) in names:
                    label = "Save (NVRAM)"
            if label:
                found.append(SaveFile(path, path.stat().st_mtime, label))
    return sorted(found, key=lambda item: (-item.modified, str(item.path)))
