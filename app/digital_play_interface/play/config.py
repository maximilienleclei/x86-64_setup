"""Per-game launch configuration storage."""

import json
from dataclasses import dataclass, asdict
from enum import Enum
from pathlib import Path

CONFIG_FILE = Path(__file__).parent / "configs.json"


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

    def to_dict(self) -> dict:
        data = asdict(self)
        data["launch_type"] = self.launch_type.value
        return {k: v for k, v in data.items() if v is not None}

    @classmethod
    def from_dict(cls, data: dict) -> "LaunchConfig":
        data = data.copy()
        data["launch_type"] = LaunchType(data["launch_type"])
        allowed = {'launch_type', 'steam_app_id', 'executable_path', 'proton_prefix', 'proton_version', 'custom_command'}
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
                if proton_path and steam_path:
                    return (
                        f'cd "{exe_dir}" && '
                        f'STEAM_COMPAT_CLIENT_INSTALL_PATH="{steam_path}" '
                        f'STEAM_COMPAT_DATA_PATH="{self.proton_prefix}" '
                        f'"{proton_path}" run "./{exe_name}"'
                    )
                elif proton_path:
                    return f'cd "{exe_dir}" && STEAM_COMPAT_DATA_PATH="{self.proton_prefix}" "{proton_path}" run "./{exe_name}"'
                else:
                    return f'cd "{exe_dir}" && WINEPREFIX="{self.proton_prefix}/pfx" wine "./{exe_name}"'
            return f'cd "{exe_dir}" && "./{exe_name}"'

        elif self.launch_type == LaunchType.CUSTOM:
            if not self.custom_command:
                raise ValueError("Custom command not set")
            return self.custom_command

        raise ValueError(f"Unknown launch type: {self.launch_type}")

    def _find_proton_path(self) -> str | None:
        if not self.proton_version:
            return None
        steam_root = Path.home() / ".steam" / "steam"
        search_paths = [
            steam_root / "steamapps" / "common",
            steam_root / "compatibilitytools.d",
            Path.home() / ".steam" / "root" / "compatibilitytools.d",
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
        for path in [Path.home() / ".local" / "share" / "Steam", Path.home() / ".steam" / "steam"]:
            if path.exists():
                return str(path)
        return None


# In-memory cache
_configs: dict[str, LaunchConfig] = {}
_loaded = False


def _load():
    global _loaded
    if _loaded:
        return
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text())
            for title, config_data in data.items():
                try:
                    _configs[title] = LaunchConfig.from_dict(config_data)
                except (KeyError, ValueError):
                    pass
        except json.JSONDecodeError:
            pass
    _loaded = True


def _save():
    data = {title: config.to_dict() for title, config in _configs.items()}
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
    if normalized_title in _configs:
        del _configs[normalized_title]
        _save()


def has_config(normalized_title: str) -> bool:
    _load()
    return normalized_title in _configs
