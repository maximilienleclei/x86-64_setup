"""Per-game launch configuration storage."""

import json
import os
import shlex
import sys
from dataclasses import asdict, dataclass, replace
from enum import Enum
from pathlib import Path

from paths import HOME, LAUNCH_CONFIGS, PROTON_PREFIXES, PROTON_VERSIONS, STEAM_HOMES
from play import crash_log, player_suggestions, proton, proton_options, steam_launch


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

# x86-64_setup's sandboxed umu-launcher (config/app/Proton/Proton.sh): <game folder> <program> [args]
UMU_OFFLINE = "x86-64-setup-umu"
UMU_ONLINE = "x86-64-setup-umu-online"
# The same sandbox for a game that plays online through the running Steam client:
# <game folder> <proton> waitforexitandrun <exe> (Proton itself, not umu)
PROTON_STEAM = "x86-64-setup-proton-steam"
PROTON_STEAM_HOME = "x86-64-setup-proton-steam-home"  # Offline, as Steam would start it, with another home's Steam client
STEAM_CLIENT = "x86-64-setup-steam"                    # x86-64_setup's sandboxed Steam (config/app/Steam/Steam.sh)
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
PROTON_PREFIX = Path(__file__).with_name("proton_prefix.py")


class LaunchType(Enum):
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
    # A Steam home (laid out as Steam's: its .steam/sdk64/steamclient.so, .local/share/Steam) whose Steam client the
    # game gets offline, started as Steam would start it (x86-64_setup's Proton.sh, x86-64-setup-proton-steam-home)
    steam_home: str | None = None
    # As Steam starts it (play/steam_launch.py): the program's arguments, the folder it runs in (else its own)
    arguments: str | None = None
    working_dir: str | None = None
    options: tuple[str, ...] = ()  # Players' launch options (play/proton_options.py), put in for one start: not saved
    logged: bool = False  # Proton says what goes wrong (play/crash_log.py); not saved either
    upscaler: str | None = None  # The newer upscaler it starts with (play/upscalers.py), for one start: not saved

    def to_dict(self) -> dict:
        data = asdict(self)
        data["launch_type"] = self.launch_type.value
        del data["options"], data["logged"], data["upscaler"]
        result = {k: v for k, v in data.items() if v is not None}
        for key in ("executable_path", "proton_prefix", "steam_home", "working_dir"):
            if key in result:
                result[key] = _contract(result[key])
        return result

    @classmethod
    def from_dict(cls, data: dict) -> "LaunchConfig":
        data = data.copy()
        data["launch_type"] = LaunchType(data["launch_type"])
        # (An "offline" key of older files is dropped: online or not is play/online.py's, per game)
        allowed = {'launch_type', 'steam_app_id', 'executable_path', 'proton_prefix', 'proton_version', 'custom_command',
                   'steam_home', 'arguments', 'working_dir'}
        for key in ("executable_path", "proton_prefix", "steam_home", "working_dir"):
            if key in data:
                data[key] = _expand(data[key])
        return cls(**{k: v for k, v in data.items() if k in allowed})

    def get_command(self, game_folder: str | None = None, online: bool = False, steam: bool = False) -> str:
        """The shell command that plays the game. game_folder: the folder a Proton
        game may see and write to (its install folder; default: game_folder_of()).
        online: with network (play/online.py); offline, a game started here has none.
        steam (online Proton games): through the running Steam client, which is
        started first if needed (and closed after, then)."""
        if self.launch_type == LaunchType.EXECUTABLE:
            if not self.executable_path:
                raise ValueError("Executable path not set")

            # Every path is shell-quoted: game folders have spaces, apostrophes, $...
            exe_path = Path(self.executable_path)
            run_in = Path(self.working_dir) if self.working_dir else exe_path.parent
            cd = f'cd {_q(str(run_in))} && '
            exe = " ".join([_q(f'./{os.path.relpath(exe_path, run_in)}'), *map(_q, steam_launch.arguments(self.arguments))])

            if self.proton_prefix and self.proton_version:
                # umu-launcher runs Proton in the Steam Linux Runtime, no Steam
                # client; x86-64_setup's sandbox (config/app/Proton/Proton.sh) shows the game only
                # its own folder, and no network unless the game is online.
                from play.emulator import which_wrapper
                wrapper = which_wrapper(UMU_ONLINE if online else UMU_OFFLINE)
                if not wrapper:
                    raise ValueError("umu-launcher is not installed (x86-64_setup: config/app/Proton/Proton.sh)")
                proton_path = self._find_proton_path()
                if not proton_path:
                    raise ValueError(f"Proton {self.proton_version} not found in {PROTON_VERSIONS}")
                folder = game_folder or game_folder_of(exe_path)
                env = (f'export PROTONPATH={_q(str(Path(proton_path).parent))} '
                       f'WINEPREFIX={_q(self.proton_prefix)} '
                       f'GAMEID=umu-{self.steam_app_id or 0} && ')
                from play.upscalers import environment
                variables, arguments = proton_options.parse(list(self.options))
                variables = {**environment(self.upscaler), **variables}
                if variables:
                    env += f'export {" ".join(f"{name}={_q(value)}" for name, value in variables.items())} && '
                exe = " ".join([exe, *map(_q, arguments)])
                # (Only the game itself: not what's prepared before it)
                logged = "".join(f"{name}={_q(value)} " for name, value in crash_log.LOGGED.items()) if self.logged else ""
                # First the prefix, for this Proton build if it had another (play/proton_prefix.py)
                prepare = f'{_q(sys.executable)} {_q(str(PROTON_PREFIX))}; '
                # Then what Steam would do before a first launch: the game's install
                # scripts (redistributables...), once each, in the same sandbox
                install = f'{_q(sys.executable)} {_q(str(INSTALL_SCRIPTS))} {_q(wrapper)} {_q(folder)}; '
                if online and steam:
                    return f'{cd}{env}{prepare}{install}{self._through_steam(folder, proton_path, exe, logged)}'
                if not online and self.steam_home_now():
                    return f'{cd}{env}{prepare}{install}{self._through_steam_home(folder, proton_path, exe, logged)}'
                return f'{cd}{env}{prepare}{install}{logged}{_q(wrapper)} {_q(folder)} {exe}'
            return self._wrap_offline(f'{cd}{exe}', online)

        elif self.launch_type == LaunchType.CUSTOM:
            if not self.custom_command:
                raise ValueError("Custom command not set")
            return self._wrap_offline(self.custom_command, online)

        raise ValueError(f"Unknown launch type: {self.launch_type}")

    def _through_steam(self, folder: str, proton_path: str, exe: str, logged: str = "") -> str:
        """Steam up, the game through Proton as Steam would start it (the variables
        it would set), Steam closed after if it was opened for the game."""
        from play.emulator import which_wrapper
        sandbox, client = which_wrapper(PROTON_STEAM), which_wrapper(STEAM_CLIENT)
        if not sandbox or not client:
            raise ValueError("Playing online through Steam needs x86-64_setup's Proton sandbox for Steam"
                             " (rebuild the system) and its Steam")
        if not self.steam_app_id:
            raise ValueError("Steam app ID not set")
        session = f'{_q(sys.executable)} {_q(str(STEAM_SESSION))} '
        steam_env = self._steam_env(folder, STEAM_IN_SANDBOX)
        return (f'{session}start {_q(client)} && {steam_env}'
                f'{logged}{_q(sandbox)} {_q(folder)} {_q(proton_path)} waitforexitandrun {exe}; '
                f'{session}stop {_q(client)}')

    def _steam_env(self, folder: str, client_path: str) -> str:
        """The variables Steam sets for a game it starts through Proton."""
        app_id = self.steam_app_id
        return (f'export STEAM_COMPAT_DATA_PATH={_q(self.proton_prefix)} '
                f'STEAM_COMPAT_SHADER_PATH={_q(str(Path(self.proton_prefix) / "shadercache"))} '
                f'STEAM_COMPAT_CLIENT_INSTALL_PATH={_q(client_path)} '
                f'STEAM_COMPAT_INSTALL_PATH={_q(folder)} STEAM_COMPAT_APP_ID={app_id} '
                f'SteamAppId={app_id} SteamGameId={app_id} && ')

    def steam_home_now(self) -> str | None:
        """Its Steam home: the one its launch config names, else paths.STEAM_HOMES/<app id> if it has a Steam
        client there now (looked at for each start: a launch config is loaded once)."""
        if self.steam_home:
            return self.steam_home
        if self.steam_app_id:
            home = STEAM_HOMES / str(self.steam_app_id)
            if (home / ".steam/sdk64/steamclient.so").is_file():
                return str(home)
        return None

    def _through_steam_home(self, folder: str, proton_path: str, exe: str, logged: str = "") -> str:
        """Offline, as Steam would start it, the game bridged to steam_home's Steam client (no Steam started)."""
        from play.emulator import which_wrapper
        sandbox = which_wrapper(PROTON_STEAM_HOME)
        if not sandbox:
            raise ValueError("This game needs x86-64_setup's Proton sandbox for a Steam home (rebuild the system)")
        if not self.steam_app_id:
            raise ValueError("Steam app ID not set")
        return (f'{self._steam_env(folder, STEAM_IN_SANDBOX)}export X86_64_SETUP_STEAM_HOME={_q(self.steam_home_now())} && '
                f'{logged}{_q(sandbox)} {_q(folder)} {_q(proton_path)} waitforexitandrun {exe}')

    @staticmethod
    def _wrap_offline(command: str, online: bool) -> str:
        if not online:
            return f"unshare --user --net /bin/sh -c {_q(command)}"
        return command

    def _find_proton_path(self) -> str | None:
        return proton.executable(self.proton_version)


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
    # Configs that started a game through the Steam client (games run without it
    # now): emptied, so Play makes a new one (its Steam ID is in sources.tsv)
    for title, data in _raw.items():
        if isinstance(data, dict) and data.get("launch_type") == "steam":
            _raw[title] = {}
    _configs = _load_file(CONFIG_FILE)
    _loaded = True


def _save():
    data = dict(_raw)
    data.update({title: config.to_dict() for title, config in _configs.items()})
    # Atomically: launch.json is synced by Proton Drive, and never to be left half-written
    from save.backup import atomic_write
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


# --- Configs made without Setup (Play on a Windows game without a usable one) ---


def is_usable(config: LaunchConfig | None) -> bool:
    """A config Play can start the game with: not one whose exe is gone. Looks at
    the disk: not on the UI thread."""
    if config is None:
        return False
    if config.launch_type == LaunchType.EXECUTABLE:
        return bool(config.executable_path) and Path(config.executable_path).is_file()
    return True


def config_to_play(config: LaunchConfig | None, folders: list[str]) -> LaunchConfig | None:
    """config with its exe in the copy to play: the first of folders (get_install_locations()'s order) that has
    it. The rest of it as it is, and launch.json too: every machine shares it, each with its own drives. One
    whose exe is there but in none of folders was picked by hand: kept. Looks at the disk: not on the UI thread."""
    if config is None or config.launch_type != LaunchType.EXECUTABLE or not config.executable_path:
        return config
    exe = Path(config.executable_path)
    inside = next((exe.relative_to(f) for f in folders if exe.is_relative_to(f)), None)
    if inside is None and exe.is_file():
        return config
    for folder in map(Path, folders):
        relative = inside
        if relative is None:  # Another machine's drive: the same game folder there
            if folder.name not in exe.parts[:-1]:
                continue
            relative = Path(*exe.parts[exe.parts.index(folder.name) + 1:])
        if (folder / relative).is_file():
            return replace(config, executable_path=str(folder / relative))
    return config


def guessed_config(title: str, names: list[str], steam_id: int | None, folders: list[str],
                   index: dict | None = None) -> LaunchConfig | None:
    """A Proton config for a Windows game installed in folders: its exe guessed
    (play.exe_guess), the newest Proton build, its prefix in ~/app/Proton/prefix
    (named after Game.title). None if no exe or no Proton build."""
    from play.exe_guess import guess_exe
    version = proton.newest()
    if version is None:
        return None
    config = LaunchConfig(LaunchType.EXECUTABLE, steam_app_id=steam_id, executable_path="",
                          proton_prefix=str(PROTON_PREFIXES / title), proton_version=version)
    # As Steam starts it, if Steam says how; else its exe guessed
    started = steam_launch.apply(replace(config, executable_path=str(Path(folders[0]) / "?")), folders) if folders else config
    if started.executable_path and Path(started.executable_path).is_file():
        return started
    exe = guess_exe(folders, names, steam_id, index)
    return replace(config, executable_path=exe) if exe else None


# --- Installation detection ---

# normalized_title -> [(platform, path)] from play.scan (game content folders on all drives)
_scanned: dict[str, list[tuple[str, str]]] = {}


def set_scanned(installed: dict[str, list[tuple[str, str]]]):
    global _scanned
    from play.scan import in_play_order
    _scanned = {title: in_play_order(locations) for title, locations in installed.items()}


def get_install_locations(normalized_title: str) -> list[tuple[str, str]]:
    """(platform, path) of every copy on this machine, the one to play first (play.scan.PLAY_ORDER)."""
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
    return False


def install_storages(normalized_title: str) -> list[str]:
    """Storage labels (play.scan.STORAGES, in that order) of every place a game is installed."""
    from play.scan import STORAGES, storage_of
    paths = [path for _, path in _scanned.get(normalized_title, [])]
    config = get_config(normalized_title)
    if config and config.launch_type == LaunchType.EXECUTABLE and config.executable_path:
        if Path(config.executable_path).exists():
            paths.append(config.executable_path)
    found = {storage_of(p) for p in paths}
    return [label for label in STORAGES if label in found]


def proton_choice(game) -> proton.Choice:
    """The Proton builds the game (library.registry.Game) can play with; none (Choice()) if it doesn't use Proton."""
    from play.emulator import uses_setup
    config = get_config(game.normalized_title)
    if not uses_setup(game.system) or game.windows_only or (config and not config.proton_version):
        return proton.Choice()
    app_id = player_suggestions.app_id(game)
    prefix = Path(config.proton_prefix) if config and config.proton_prefix else PROTON_PREFIXES / game.title
    return proton.choice(game.normalized_title, prefix, tuple(player_suggestions.suggestions(app_id)),
                         tuple(player_suggestions.fixes(app_id, proton.newest())))
