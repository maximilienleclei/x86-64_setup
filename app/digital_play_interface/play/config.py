"""Per-game launch configuration storage."""

import json
import socket
from dataclasses import dataclass, asdict
from enum import Enum
from pathlib import Path

_SHARED_DRIVES = [
    Path.home() / "local" / "storage" / drive
    for drive in ("h", "i", "j")
]

SHARED_CONFIG_FILE = Path(__file__).parent / "launch_common.json"
LOCAL_CONFIG_FILE = Path(__file__).parent / f"launch_{socket.gethostname()}.json"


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
        return cls(**{k: v for k, v in data.items() if k in allowed})

    def get_command(self) -> str:
        if self.launch_type == LaunchType.STEAM:
            if not self.steam_app_id:
                raise ValueError("Steam app ID not set")
            return f"steam steam://rungameid/{self.steam_app_id}"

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
        steam_root = Path("/home/maximilienleclei/.local/share/Steam")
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
            Path("/home/maximilienleclei/.local/share/Steam"),
            Path("/home/maximilienleclei/local/app/Steam/.local/share/Steam"),
        ]:
            if path.exists():
                return str(path)
        return None


def _is_shared_config(config: LaunchConfig) -> bool:
    """Check if config should be stored in the shared (cross-machine) file."""
    if config.launch_type == LaunchType.STEAM:
        return True
    path_to_check = None
    if config.launch_type == LaunchType.EXECUTABLE:
        path_to_check = config.executable_path
    elif config.launch_type == LaunchType.CUSTOM:
        path_to_check = config.custom_command
    if path_to_check:
        for drive in _SHARED_DRIVES:
            if path_to_check.startswith(str(drive)):
                return True
    return False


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


# In-memory caches
_shared_configs: dict[str, LaunchConfig] = {}
_local_configs: dict[str, LaunchConfig] = {}
_loaded = False


def _load():
    global _loaded, _shared_configs, _local_configs
    if _loaded:
        return
    _shared_configs = _load_file(SHARED_CONFIG_FILE)
    _local_configs = _load_file(LOCAL_CONFIG_FILE)
    _loaded = True


def _save_shared():
    data = {title: config.to_dict() for title, config in _shared_configs.items()}
    SHARED_CONFIG_FILE.write_text(json.dumps(data, indent=2))


def _save_local():
    data = {title: config.to_dict() for title, config in _local_configs.items()}
    LOCAL_CONFIG_FILE.write_text(json.dumps(data, indent=2))


def get_config(normalized_title: str) -> LaunchConfig | None:
    _load()
    return _local_configs.get(normalized_title) or _shared_configs.get(normalized_title)


def set_config(normalized_title: str, config: LaunchConfig):
    _load()
    if _is_shared_config(config):
        _shared_configs[normalized_title] = config
        _save_shared()
        if normalized_title in _local_configs:
            del _local_configs[normalized_title]
            _save_local()
    else:
        _local_configs[normalized_title] = config
        _save_local()
        if normalized_title in _shared_configs:
            del _shared_configs[normalized_title]
            _save_shared()


def remove_config(normalized_title: str):
    _load()
    if normalized_title in _shared_configs:
        del _shared_configs[normalized_title]
        _save_shared()
    if normalized_title in _local_configs:
        del _local_configs[normalized_title]
        _save_local()


def has_config(normalized_title: str) -> bool:
    _load()
    return normalized_title in _local_configs or normalized_title in _shared_configs
