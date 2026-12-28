"""Games built on Rewired (a Unity input library) take every player who comes, not 4 at most.

Rewired as most games set it up reads an Xbox controller through XInput, which has 4 slots: a fifth player's
controller does nothing. Its other way, Windows.Gaming.Input, takes 8, and Wine has it. Before a game starts
(ui/interface/auto_config.py's AutoConfigJob, off the UI thread), its Rewired settings (its Input Manager's, in the
game's data) are switched to that: two bytes of the file they're in (useXInput off, useWindowsGamingInput on), the
rest as it was; a Rewired too old for it (before 1.1.39) only without XInput (its RawInput or DirectInput then reads
every player, in the order Wine lists them). Read through Windows.Gaming.Input, Rewired numbers the players the
other way round from Wine's list of the controllers, so such a game's players' pads (x86-64_setup's
config/app/Proton/player_pads.py) are made in reverse: pads_reversed(), which launch.py passes on (PAD_ORDER_ENV).

A game updated gets its file back: its next start switches it again. What was found is kept per game folder in
CACHE (the file's size and time: nothing is read again until it changes). A game without Rewired, or whose settings
aren't in its data's own files (an asset bundle, or the game's own options: Pummel Party's), is left as it is.
"""

import json
import logging
import os
from pathlib import Path

from paths import CACHE_DIR

log = logging.getLogger("play.rewired")

CACHE = CACHE_DIR / "rewired.json"
PAD_ORDER_ENV = "X86_64_SETUP_PAD_ORDER"  # "reversed": the players' pads, P1's last (config/app/Proton/Proton.sh)
MARK = b"RewiredConsts"  # In every Input Manager's settings (its editor's default names): which files to read


def data_folder(folder: str | Path) -> Path | None:
    """The game's Unity data folder (<exe name>_Data) if Rewired is in it (its Mono assemblies)."""
    for data in Path(folder).glob("*_Data"):
        if (data / "Managed/Rewired_Core.dll").is_file():
            return data
    return None


def _candidates(data: Path) -> list[Path]:
    """The data's serialized files that may hold the Input Manager (the scenes first: it lives in one)."""
    skipped = (".resS", ".resource", ".json", ".config", ".info", ".dll")
    names = [p for p in data.iterdir() if p.is_file() and p.suffix not in skipped]
    first = sorted((p for p in names if p.name.startswith("level")), key=lambda p: (len(p.name), p.name))
    return first + sorted(p for p in names if p not in first)


def _contains(path: Path, mark: bytes) -> bool:
    with open(path, "rb") as file:
        tail = b""
        while chunk := file.read(1 << 20):
            if mark in tail + chunk:
                return True
            tail = chunk[-len(mark):]
    return False


def _stamp(path: Path) -> list[int]:
    status = path.stat()
    return [status.st_size, status.st_mtime_ns]


def _load_cache() -> dict:
    try:
        return json.loads(CACHE.read_text())
    except (OSError, ValueError):
        return {}


def _save_cache(cache: dict):
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        temporary = CACHE.with_suffix(".tmp")
        temporary.write_text(json.dumps(cache, indent=1))
        temporary.replace(CACHE)
    except OSError as e:
        log.warning(f"Rewired's cache not written: {e}")


def choose(settings: dict, windows: dict) -> bool | None:
    """Rewired's settings (its configVars, and their platformVars_windowsStandalone) set to read every player:
    through Windows.Gaming.Input if its Rewired has it (True), else without XInput (False: its primary input,
    RawInput or DirectInput, then reads the Xbox controllers too, in Wine's order); None: not Rewired's settings."""
    if "useXInput" not in settings:
        return None
    settings["useXInput"] = 0
    if "useWindowsGamingInput" not in windows:
        return False
    windows["useWindowsGamingInput"] = 1
    return True


def switch(data: Path) -> tuple[Path, bool] | None:
    """The Input Manager's file and whether it reads through Windows.Gaming.Input now (its settings switched by
    choose() if they weren't); None: none found."""
    import UnityPy
    from UnityPy.helpers.TypeTreeGenerator import TypeTreeGenerator

    generator = None
    for path in _candidates(data):
        if not _contains(path, MARK):
            continue
        # (With the global managers: they hold the scripts the objects are of)
        managers = [str(m) for m in (data / "globalgamemanagers.assets", data / "globalgamemanagers") if m.is_file()]
        env = UnityPy.load(str(path), *[m for m in managers if m != str(path)])
        if not env.objects:
            continue
        for obj in env.objects:
            if obj.type.name != "MonoBehaviour" or obj.assets_file.name != path.name:
                continue
            try:
                script = obj.read(check_read=False).m_Script.read()
            except Exception:
                continue
            if (script.m_Namespace, script.m_ClassName) != ("Rewired", "InputManager"):
                continue
            if generator is None:  # (Its fields' types, from the game's assemblies: once found, a few seconds)
                generator = TypeTreeGenerator(obj.assets_file.unity_version)
                generator.load_local_game(str(data.parent))
            env.typetree_generator = generator
            tree = obj.read_typetree()
            settings = tree.get("_userData", {}).get("configVars", {})
            windows = settings.get("platformVars_windowsStandalone", {})
            before = (settings.get("useXInput"), windows.get("useWindowsGamingInput"))
            through_wgi = choose(settings, windows)
            if through_wgi is None:
                return None
            if (settings.get("useXInput"), windows.get("useWindowsGamingInput")) == before:
                return path, through_wgi
            obj.save_typetree(tree)
            new = obj.assets_file.save()
            if len(new) != path.stat().st_size:  # (Only flags change: anything else, leave it be)
                log.warning(f"Rewired's settings in {path}: the file would change size, left as it is")
                return None
            temporary = path.with_name(path.name + ".x86-64-setup")
            temporary.write_bytes(new)
            os.chmod(temporary, path.stat().st_mode)
            temporary.replace(path)
            way = "Windows.Gaming.Input" if through_wgi else "RawInput or DirectInput, without XInput"
            log.info(f"Rewired in {path}: through {way} now (every player, not 4)")
            return path, through_wgi
    return None


def prepare(folder: str | Path) -> bool:
    """The game in this folder switched if it needs to (see the module); whether its pads go in reverse."""
    data = data_folder(folder)
    if data is None:
        return False
    cache = _load_cache()
    key = str(Path(folder).resolve())
    kept = cache.get(key)
    if kept and kept.get("file") and Path(kept["file"]).is_file() and _stamp(Path(kept["file"])) == kept["stamp"]:
        return bool(kept["reversed"])
    if kept and kept.get("file") is None and kept.get("stamp") == _stamp(data / "Managed/Rewired_Core.dll"):
        return False
    try:
        found = switch(data)
    except Exception:
        log.exception(f"Rewired's settings in {data} unread")
        return False
    if found is None:
        cache[key] = {"file": None, "stamp": _stamp(data / "Managed/Rewired_Core.dll"), "reversed": False}
    else:
        path, through_wgi = found
        cache[key] = {"file": str(path), "stamp": _stamp(path), "reversed": through_wgi}
    _save_cache(cache)
    return bool(cache[key]["reversed"])


def pads_reversed(folder: str | Path | None) -> bool:
    """Whether the game in this folder had its pads in reverse at its last prepare() (nothing read: the UI thread's)."""
    if not folder:
        return False
    return bool(_load_cache().get(str(Path(folder).resolve()), {}).get("reversed"))
