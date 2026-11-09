"""Per-game launch configuration storage."""

import json
from dataclasses import dataclass, asdict
from enum import Enum
from pathlib import Path

HOME = Path.home()


def _expand(path: str | None) -> str | None:
    """Expand a leading ~ so launch.json stays portable across machines."""
    return str(Path(path).expanduser()) if path and path.startswith("~") else path


def _contract(path: str | None) -> str | None:
    """Replace the home dir prefix with ~ for storage."""
    if path and (path == str(HOME) or path.startswith(str(HOME) + "/")):
        return "~" + path[len(str(HOME)):]
    return path

CONFIG_FILE = Path(__file__).parent / "launch.json"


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
    offline: bool = True
    skip_steam_wrapper: bool = False

    def to_dict(self) -> dict:
        data = asdict(self)
        data["launch_type"] = self.launch_type.value
        result = {k: v for k, v in data.items() if v is not None}
        for key in ("executable_path", "proton_prefix"):
            if key in result:
                result[key] = _contract(result[key])
        if self.offline:
            result.pop("offline", None)
        if not self.skip_steam_wrapper:
            result.pop("skip_steam_wrapper", None)
        return result

    @classmethod
    def from_dict(cls, data: dict) -> "LaunchConfig":
        data = data.copy()
        data["launch_type"] = LaunchType(data["launch_type"])
        if "offline" in data:
            data["offline"] = bool(data["offline"])
        allowed = {'launch_type', 'steam_app_id', 'executable_path', 'proton_prefix', 'proton_version', 'custom_command', 'offline', 'skip_steam_wrapper'}
        for key in ("executable_path", "proton_prefix"):
            if key in data:
                data[key] = _expand(data[key])
        return cls(**{k: v for k, v in data.items() if k in allowed})

    def get_command(self) -> str:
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
                f'HOME="{steam_home}" "{remote}" steam://rungameid/{app_id}; '
                f'sleep 3; '
                f'while pgrep -f "[r]eaper SteamLaunch AppId={app_id}" >/dev/null 2>&1; do sleep 2; done'
            )

        elif self.launch_type == LaunchType.EXECUTABLE:
            if not self.executable_path:
                raise ValueError("Executable path not set")

            exe_path = Path(self.executable_path)
            exe_dir = exe_path.parent
            exe_name = exe_path.name

            if self.proton_prefix and self.proton_version:
                proton_path = self._find_proton_path()
                steam_path = self._find_steam_path()
                steam_id_env = ''
                if self.steam_app_id:
                    steam_id_env = f'SteamAppId={self.steam_app_id} SteamGameId={self.steam_app_id} '
                umu_env = ''
                if self.skip_steam_wrapper:
                    umu_id = self.steam_app_id or 0
                    umu_env = f'UMU_ID=umu-{umu_id} '
                if proton_path and steam_path:
                    cmd = (
                        f'cd "{exe_dir}" && '
                        f'{steam_id_env}'
                        f'{umu_env}'
                        f'STEAM_COMPAT_CLIENT_INSTALL_PATH="{steam_path}" '
                        f'STEAM_COMPAT_DATA_PATH="{self.proton_prefix}" '
                        f'"{proton_path}" waitforexitandrun "./{exe_name}"; '
                        f'WINEPREFIX="{self.proton_prefix}/pfx" wineserver -k'
                    )
                elif proton_path:
                    cmd = f'cd "{exe_dir}" && {steam_id_env}{umu_env}STEAM_COMPAT_DATA_PATH="{self.proton_prefix}" "{proton_path}" waitforexitandrun "./{exe_name}"; WINEPREFIX="{self.proton_prefix}/pfx" wineserver -k'
                else:
                    cmd = f'cd "{exe_dir}" && WINEPREFIX="{self.proton_prefix}/pfx" wine "./{exe_name}"; WINEPREFIX="{self.proton_prefix}/pfx" wineserver -k'
                return self._wrap_offline(cmd)
            return self._wrap_offline(f'cd "{exe_dir}" && "./{exe_name}"')

        elif self.launch_type == LaunchType.CUSTOM:
            if not self.custom_command:
                raise ValueError("Custom command not set")
            return self._wrap_offline(self.custom_command)

        raise ValueError(f"Unknown launch type: {self.launch_type}")

    def _wrap_offline(self, command: str) -> str:
        if self.offline:
            return f"unshare --user --net /bin/sh -c {self._shell_quote(command)}"
        return command

    @staticmethod
    def _shell_quote(s: str) -> str:
        return "'" + s.replace("'", "'\"'\"'") + "'"

    def _find_proton_path(self) -> str | None:
        if not self.proton_version:
            return None
        steam_root = HOME / ".local/share/Steam"
        search_paths = [
            steam_root / "steamapps" / "common",
            steam_root / "compatibilitytools.d",
            Path("/usr/share/steam/compatibilitytools.d"),
        ]
        for base_path in search_paths:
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
        for path in [
            HOME / ".local/share/Steam",
            HOME / "local/app/Steam/.local/share/Steam",
        ]:
            if path.exists():
                return str(path)
        return None

    @staticmethod
    def _find_steam_home() -> str:
        """Find the HOME directory where Steam's .steam/ dir lives."""
        for home in [
            HOME / "local/app/Steam",
            HOME,
        ]:
            if (home / ".steam" / "steam.pipe").exists():
                return str(home)
        return str(HOME)

    @staticmethod
    def _find_steam_remote() -> str | None:
        """Find steam-runtime-steam-remote binary."""
        for steam in [
            HOME / "local/app/Steam/.local/share/Steam",
            HOME / ".local/share/Steam",
        ]:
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
    CONFIG_FILE.write_text(json.dumps(data, indent=2))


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


def _is_steam_game_installed(app_id: int | None) -> bool:
    return _steam_library(app_id) is not None


# normalized_title -> [(platform, path)] from play.scan (game content folders on all drives)
_scanned: dict[str, list[tuple[str, str]]] = {}


def set_scanned(installed: dict[str, list[tuple[str, str]]]):
    global _scanned
    _scanned = installed


def get_install_locations(normalized_title: str) -> list[tuple[str, str]]:
    return _scanned.get(normalized_title, [])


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

_INCOMPATIBLE_FILE = Path(__file__).parent / "incompatible.json"


def get_incompatible_games() -> set[str]:
    if _INCOMPATIBLE_FILE.exists():
        return set(json.loads(_INCOMPATIBLE_FILE.read_text()))
    return set()


# --- Steam launch options sync ---

_PROTON_PREFIX_BASE = HOME / "local/proton_prefixes"
_STEAM_PATHS = [
    HOME / ".local/share/Steam",
    HOME / "local/app/Steam/.local/share/Steam",
]


def _find_localconfig() -> Path | None:
    for steam_path in _STEAM_PATHS:
        userdata = steam_path / "userdata"
        if not userdata.exists():
            continue
        for user_dir in userdata.iterdir():
            if user_dir.is_dir() and user_dir.name.isdigit():
                vdf_path = user_dir / "config" / "localconfig.vdf"
                if vdf_path.exists():
                    return vdf_path
    return None


def sync_steam_launch_options() -> int:
    """Set STEAM_COMPAT_DATA_PATH for all installed Steam games in localconfig.vdf.

    Returns the number of games updated, or 0 if nothing changed.
    Restarts Steam if changes are made while it's running.
    """
    import subprocess
    import time
    import vdf
    from play.list_steam_games import scan_steam_manifests

    vdf_path = _find_localconfig()
    if not vdf_path:
        return 0

    # Get all installed Steam games: {appid: name}
    all_games = scan_steam_manifests()
    installed = {
        int(data["appid"]): name
        for name, data in all_games.items()
        if data["installed"]
    }
    if not installed:
        return 0

    # Read current VDF
    with open(vdf_path) as f:
        data = vdf.load(f)

    apps = (
        data.setdefault("UserLocalConfigStore", {})
        .setdefault("Software", {})
        .setdefault("Valve", {})
        .setdefault("Steam", {})
        .setdefault("apps", {})
    )

    # Diff: find games that need updating
    changes = 0
    for appid, name in installed.items():
        app_key = str(appid)
        prefix = _PROTON_PREFIX_BASE / name
        desired = f'mkdir -p "{prefix}" && STEAM_COMPAT_DATA_PATH="{prefix}" %command%'
        if app_key not in apps:
            apps[app_key] = {}
        if apps[app_key].get("LaunchOptions") != desired:
            apps[app_key]["LaunchOptions"] = desired
            changes += 1

    if not changes:
        return 0

    # Steam must not be running when we write (it overwrites on shutdown)
    if subprocess.run(
        ["pgrep", "-x", "steam"], capture_output=True
    ).returncode == 0:
        raise RuntimeError(
            "Steam is running — close it before syncing launch options"
        )

    # Write updated VDF
    with open(vdf_path, "w") as f:
        vdf.dump(data, f, pretty=True)

    return changes


def populate_steam_configs() -> int:
    """Add launch configs to launch.json for all installed Steam games.

    Only fills in games that have empty {} skeleton entries or no entry.
    Never overwrites existing configs. Returns the number of games added.
    """
    from play.list_steam_games import scan_steam_manifests
    from library.merge.run import normalize_title

    all_games = scan_steam_manifests()
    installed = {
        normalize_title(name): int(data["appid"])
        for name, data in all_games.items()
        if data["installed"]
    }

    _load()
    added = 0
    for norm_title, appid in installed.items():
        # Skip games that already have a real config
        if norm_title in _configs:
            continue
        config = LaunchConfig(
            launch_type=LaunchType.STEAM,
            steam_app_id=appid,
        )
        _configs[norm_title] = config
        added += 1

    if added:
        _save()
    return added
