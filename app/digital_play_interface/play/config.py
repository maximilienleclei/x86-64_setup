"""Per-game launch configuration storage."""

import json
import re
import shlex
import sys
from dataclasses import dataclass, asdict
from enum import Enum
from pathlib import Path

from paths import HOME, INCOMPATIBLE_GAMES, LAUNCH_CONFIGS, PROTON_DIRS, PROTON_PREFIXES, PROTON_VERSIONS, STEAM_NATIVE, STEAM_SANDBOXED, STEAM_SANDBOX_HOME


def _expand(path: str | None) -> str | None:
    """Expand a leading ~ so launch.json stays portable across machines."""
    return str(Path(path).expanduser()) if path and path.startswith("~") else path


def _contract(path: str | None) -> str | None:
    """Replace the home dir prefix with ~ for storage."""
    if path and (path == str(HOME) or path.startswith(str(HOME) + "/")):
        return "~" + path[len(str(HOME)):]
    return path

CONFIG_FILE = LAUNCH_CONFIGS

_q = shlex.quote

# x86-64_setup's sandboxed umu-launcher (app/Proton.sh): <game folder> <program> [args]
UMU_OFFLINE = "x86-64-setup-umu"
UMU_ONLINE = "x86-64-setup-umu-online"
# The same sandbox for a game that plays online through the running Steam client:
# <game folder> <proton> waitforexitandrun <exe> (Proton itself, not umu)
PROTON_STEAM = "x86-64-setup-proton-steam"
STEAM_CLIENT = "x86-64-setup-steam"                    # x86-64_setup's sandboxed Steam (app/Steam.sh)
STEAM_IN_SANDBOX = "/home/max/.local/share/Steam"      # Where Steam's files are, as its links name them


def game_folder_of(exe: Path, install_folders: list[str] = ()) -> str:
    """The folder a Proton game may see: the install folder holding its exe (from
    play.scan), else its steamapps/common/<game> folder, else the exe's folder."""
    for folder in install_folders:
        if exe.is_relative_to(folder):
            return folder
    for parent in exe.parents:
        if parent.parent.name == "common" and parent.parent.parent.name == "steamapps":
            return str(parent)
    return str(exe.parent)


INSTALL_SCRIPTS = Path(__file__).with_name("install_scripts.py")
STEAM_SESSION = Path(__file__).with_name("steam_session.py")


class LaunchType(Enum):
    STEAM = "steam"
    EXECUTABLE = "executable"
    CUSTOM = "custom"


@dataclass
class LaunchConfig:
    launch_type: LaunchType
    steam_app_id: int | None = None
    executable_path: str | None = None
    proton_prefix: str | None = None
    proton_version: str | None = None
    custom_command: str | None = None
    skip_steam_wrapper: bool = False

    def to_dict(self) -> dict:
        data = asdict(self)
        data["launch_type"] = self.launch_type.value
        result = {k: v for k, v in data.items() if v is not None}
        for key in ("executable_path", "proton_prefix"):
            if key in result:
                result[key] = _contract(result[key])
        if not self.skip_steam_wrapper:
            result.pop("skip_steam_wrapper", None)
        return result

    @classmethod
    def from_dict(cls, data: dict) -> "LaunchConfig":
        data = data.copy()
        data["launch_type"] = LaunchType(data["launch_type"])
        # (An "offline" key of older files is dropped: online or not is play/online.py's, per game)
        allowed = {'launch_type', 'steam_app_id', 'executable_path', 'proton_prefix', 'proton_version', 'custom_command', 'skip_steam_wrapper'}
        for key in ("executable_path", "proton_prefix"):
            if key in data:
                data[key] = _expand(data[key])
        return cls(**{k: v for k, v in data.items() if k in allowed})

    def get_command(self, game_folder: str | None = None, online: bool = False, steam: bool = False) -> str:
        """The shell command that plays the game. game_folder: the folder a Proton
        game may see and write to (its install folder; default: game_folder_of()).
        online: with network (play/online.py); offline, a game started here has none.
        steam (online Proton games): through the running Steam client, which is
        started first if needed (and closed after, then)."""
        if self.launch_type == LaunchType.STEAM:
            if not self.steam_app_id:
                raise ValueError("Steam app ID not set")
            remote = self._find_steam_remote()
            if not remote:
                raise ValueError("Steam not found — is Steam installed?")
            # steam-runtime-steam-remote uses $HOME to find the pipe;
            # Steam runs sandboxed with HOME remapped, so point at its data dir
            steam_home = self._find_steam_home()
            app_id = self.steam_app_id
            # Send URL to Steam, then wait for the game process to exit.
            # [r]eaper bracket trick prevents pgrep from matching itself.
            return (
                f'HOME={_q(steam_home)} {_q(remote)} steam://rungameid/{app_id}; '
                f'sleep 3; '
                f'while pgrep -f "[r]eaper SteamLaunch AppId={app_id}" >/dev/null 2>&1; do sleep 2; done'
            )

        elif self.launch_type == LaunchType.EXECUTABLE:
            if not self.executable_path:
                raise ValueError("Executable path not set")

            # Every path is shell-quoted: game folders have spaces, apostrophes, $...
            exe_path = Path(self.executable_path)
            cd = f'cd {_q(str(exe_path.parent))} && '
            exe = _q(f'./{exe_path.name}')

            if self.proton_prefix and self.proton_version:
                # umu-launcher runs Proton in the Steam Linux Runtime, no Steam
                # client; x86-64_setup's sandbox (app/Proton.sh) shows the game only
                # its own folder, and no network unless the game is online.
                from play.emulator import which_wrapper
                wrapper = which_wrapper(UMU_ONLINE if online else UMU_OFFLINE)
                if not wrapper:
                    raise ValueError("umu-launcher is not installed (x86-64_setup: app/Proton.sh)")
                proton_path = self._find_proton_path()
                if not proton_path:
                    raise ValueError(f"Proton {self.proton_version} not found in {PROTON_VERSIONS}")
                folder = game_folder or game_folder_of(exe_path)
                env = (f'export PROTONPATH={_q(str(Path(proton_path).parent))} '
                       f'WINEPREFIX={_q(self.proton_prefix)} '
                       f'GAMEID=umu-{self.steam_app_id or 0} && ')
                # First what Steam would do before a first launch: the game's install
                # scripts (redistributables...), once each, in the same sandbox
                install = f'{_q(sys.executable)} {_q(str(INSTALL_SCRIPTS))} {_q(wrapper)} {_q(folder)}; '
                if online and steam:
                    return f'{cd}{env}{install}{self._through_steam(folder, proton_path, exe)}'
                return f'{cd}{env}{install}{_q(wrapper)} {_q(folder)} {exe}'
            return self._wrap_offline(f'{cd}{exe}', online)

        elif self.launch_type == LaunchType.CUSTOM:
            if not self.custom_command:
                raise ValueError("Custom command not set")
            return self._wrap_offline(self.custom_command, online)

        raise ValueError(f"Unknown launch type: {self.launch_type}")

    def _through_steam(self, folder: str, proton_path: str, exe: str) -> str:
        """Steam up, the game through Proton as Steam would start it (the variables
        it would set), Steam closed after if it was opened for the game."""
        from play.emulator import which_wrapper
        sandbox, client = which_wrapper(PROTON_STEAM), which_wrapper(STEAM_CLIENT)
        if not sandbox or not client:
            raise ValueError("Playing online through Steam needs x86-64_setup's Proton sandbox for Steam"
                             " (rebuild the system) and its Steam")
        if not self.steam_app_id:
            raise ValueError("Steam app ID not set")
        app_id = self.steam_app_id
        session = f'{_q(sys.executable)} {_q(str(STEAM_SESSION))} '
        steam_env = (f'export STEAM_COMPAT_DATA_PATH={_q(self.proton_prefix)} '
                     f'STEAM_COMPAT_SHADER_PATH={_q(str(Path(self.proton_prefix) / "shadercache"))} '
                     f'STEAM_COMPAT_CLIENT_INSTALL_PATH={_q(STEAM_IN_SANDBOX)} '
                     f'STEAM_COMPAT_INSTALL_PATH={_q(folder)} STEAM_COMPAT_APP_ID={app_id} '
                     f'SteamAppId={app_id} SteamGameId={app_id} && ')
        return (f'{session}start {_q(client)} && {steam_env}'
                f'{_q(sandbox)} {_q(folder)} {_q(proton_path)} waitforexitandrun {exe}; '
                f'{session}stop {_q(client)}')

    @staticmethod
    def _wrap_offline(command: str, online: bool) -> str:
        if not online:
            return f"unshare --user --net /bin/sh -c {_q(command)}"
        return command

    def _find_proton_path(self) -> str | None:
        if not self.proton_version:
            return None
        for base_path in PROTON_DIRS:
            if not base_path.exists():
                continue
            for proton_dir in base_path.iterdir():
                if self.proton_version.lower() in proton_dir.name.lower():
                    proton_exe = proton_dir / "proton"
                    if proton_exe.exists():
                        return str(proton_exe)
        return None

    @staticmethod
    def _find_steam_path() -> str | None:
        for path in (STEAM_NATIVE, STEAM_SANDBOXED):
            if path.exists():
                return str(path)
        return None

    @staticmethod
    def _find_steam_home() -> str:
        """Find the HOME directory where Steam's .steam/ dir lives."""
        for home in (STEAM_SANDBOX_HOME, HOME):
            if (home / ".steam" / "steam.pipe").exists():
                return str(home)
        return str(HOME)

    @staticmethod
    def _find_steam_remote() -> str | None:
        """Find steam-runtime-steam-remote binary."""
        for steam in (STEAM_SANDBOXED, STEAM_NATIVE):
            remote = steam / "ubuntu12_32/steam-runtime/amd64/usr/bin/steam-runtime-steam-remote"
            if remote.exists():
                return str(remote)
        return None


def _load_file(path: Path) -> dict[str, LaunchConfig]:
    configs = {}
    if path.exists():
        try:
            data = json.loads(path.read_text())
            for title, config_data in data.items():
                try:
                    configs[title] = LaunchConfig.from_dict(config_data)
                except (KeyError, ValueError):
                    pass
        except json.JSONDecodeError:
            pass
    return configs


_configs: dict[str, LaunchConfig] = {}
_raw: dict[str, dict] = {}  # preserves skeleton entries (empty {})
_loaded = False


def _load():
    global _loaded, _configs, _raw
    if _loaded:
        return
    if CONFIG_FILE.exists():
        try:
            _raw = json.loads(CONFIG_FILE.read_text())
        except json.JSONDecodeError:
            _raw = {}
    _configs = _load_file(CONFIG_FILE)
    _loaded = True


def _save():
    data = dict(_raw)
    data.update({title: config.to_dict() for title, config in _configs.items()})
    # Atomically: launch.json is synced by Dropbox, and never to be left half-written
    from save.session import atomic_write
    atomic_write(CONFIG_FILE, json.dumps(data, indent=2))


def get_config(normalized_title: str) -> LaunchConfig | None:
    _load()
    return _configs.get(normalized_title)


def set_config(normalized_title: str, config: LaunchConfig):
    _load()
    _configs[normalized_title] = config
    _save()


def remove_config(normalized_title: str):
    _load()
    removed = False
    if normalized_title in _configs:
        del _configs[normalized_title]
        removed = True
    if normalized_title in _raw:
        _raw[normalized_title] = {}
        removed = True
    if removed:
        _save()


def has_config(normalized_title: str) -> bool:
    _load()
    return normalized_title in _configs


# --- Configs made without Setup (Play on a Windows game without a usable one) ---


def _version_key(name: str) -> list:
    """"GE-Proton11-12" -> [..., 11, ..., 12]: numbers compared as numbers."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def default_proton_version(versions_dir: Path = PROTON_VERSIONS) -> str | None:
    """The newest Proton build in ~/app/Proton/version (None if there's none)."""
    try:
        builds = [d.name for d in versions_dir.iterdir() if (d / "proton").is_file()]
    except OSError:
        return None
    return max(builds, key=_version_key, default=None)


def is_usable(config: LaunchConfig | None) -> bool:
    """A config Play can start the game with: not a Steam-client one (games run
    without Steam now), nor one whose exe is gone. Looks at the disk: not on the
    UI thread."""
    if config is None or config.launch_type == LaunchType.STEAM:
        return False
    if config.launch_type == LaunchType.EXECUTABLE:
        return bool(config.executable_path) and Path(config.executable_path).is_file()
    return True


def guessed_config(title: str, names: list[str], steam_id: int | None, folders: list[str],
                   index: dict | None = None) -> LaunchConfig | None:
    """A Proton config for a Windows game installed in folders: its exe guessed
    (play.exe_guess), the newest Proton build, its prefix in ~/app/Proton/prefix
    (named after Game.title). None if no exe or no Proton build."""
    from play.exe_guess import guess_exe
    exe = guess_exe(folders, names, steam_id, index)
    version = default_proton_version()
    if exe is None or version is None:
        return None
    return LaunchConfig(LaunchType.EXECUTABLE, steam_app_id=steam_id, executable_path=exe,
                        proton_prefix=str(PROTON_PREFIXES / title), proton_version=version)


# --- Installation detection ---

# Installed Steam app ID -> its library's steamapps folder
_installed_appids: dict[int, str] | None = None


def _steam_library(app_id: int | None) -> str | None:
    """steamapps folder holding an installed Steam game (None if not installed)."""
    global _installed_appids
    if app_id is None:
        return None
    if _installed_appids is None:
        from play.list_steam_games import scan_steam_manifests
        _installed_appids = {
            int(data["appid"]): data["library"]
            for data in scan_steam_manifests().values()
            if data["installed"]
        }
    return _installed_appids.get(app_id)


def refresh_steam():
    """Look at Steam's installed games again next time (they're listed once, then kept)."""
    global _installed_appids
    _installed_appids = None


def _is_steam_game_installed(app_id: int | None) -> bool:
    return _steam_library(app_id) is not None


# normalized_title -> [(platform, path)] from play.scan (game content folders on all drives)
_scanned: dict[str, list[tuple[str, str]]] = {}


def set_scanned(installed: dict[str, list[tuple[str, str]]]):
    global _scanned
    _scanned = installed


def get_install_locations(normalized_title: str) -> list[tuple[str, str]]:
    return _scanned.get(normalized_title, [])


def games_at(path: str | Path) -> list[str]:
    """Every game (normalized titles) the folder/file at path holds: several for
    a bundle like "DOOM, DOOM II, Final DOOM"."""
    path = str(path)
    return [title for title, locations in _scanned.items() if any(p == path for _, p in locations)]


def is_installed(normalized_title: str) -> bool:
    """Found in a game content folder (play.scan), or installed per its launch config."""
    if normalized_title in _scanned:
        return True
    config = get_config(normalized_title)
    if not config:
        return False
    if config.launch_type == LaunchType.EXECUTABLE:
        return config.executable_path is not None and Path(config.executable_path).exists()
    if config.launch_type == LaunchType.STEAM:
        return _is_steam_game_installed(config.steam_app_id)
    return False


def install_storages(normalized_title: str) -> list[str]:
    """Storage labels (play.scan.STORAGES, in that order) of every place a game is installed."""
    from play.scan import STORAGES, storage_of
    paths = [path for _, path in _scanned.get(normalized_title, [])]
    config = get_config(normalized_title)
    if config and config.launch_type == LaunchType.EXECUTABLE and config.executable_path:
        if Path(config.executable_path).exists():
            paths.append(config.executable_path)
    elif config and config.launch_type == LaunchType.STEAM:
        library = _steam_library(config.steam_app_id)
        if library:
            paths.append(library)
    found = {storage_of(p) for p in paths}
    return [label for label in STORAGES if label in found]


# --- Linux incompatibility ---

_INCOMPATIBLE_FILE = INCOMPATIBLE_GAMES


def get_incompatible_games() -> set[str]:
    if _INCOMPATIBLE_FILE.exists():
        return set(json.loads(_INCOMPATIBLE_FILE.read_text()))
    return set()
