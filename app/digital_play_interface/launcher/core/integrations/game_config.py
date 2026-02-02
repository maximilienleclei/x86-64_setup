"""Per-game launch configuration management."""

import json
import logging
from dataclasses import dataclass, asdict
from enum import Enum
from pathlib import Path
from typing import Optional

from ..data.launcher_config import get_config_dir

log = logging.getLogger("launcher.game_config")


class LaunchType(Enum):
    """Type of game launcher/source."""
    STEAM = "steam"
    EXECUTABLE = "executable"
    CUSTOM = "custom"


@dataclass
class GameLaunchConfig:
    """Configuration for launching a specific game."""
    launch_type: LaunchType
    # Steam
    steam_app_id: Optional[int] = None
    # Executable
    executable_path: Optional[str] = None
    proton_prefix: Optional[str] = None  # Path to Proton prefix for Windows games
    proton_version: Optional[str] = None  # e.g., "proton-cachyos-slr"
    # Custom command
    custom_command: Optional[str] = None

    def to_dict(self) -> dict:
        """Convert to dictionary for JSON serialization."""
        data = asdict(self)
        data["launch_type"] = self.launch_type.value
        # Remove None values to keep config clean
        return {k: v for k, v in data.items() if v is not None}

    @classmethod
    def from_dict(cls, data: dict) -> "GameLaunchConfig":
        """Create from dictionary."""
        data = data.copy()
        data["launch_type"] = LaunchType(data["launch_type"])
        # Handle legacy configs that might have removed fields
        allowed_fields = {'launch_type', 'steam_app_id', 'executable_path',
                         'proton_prefix', 'proton_version', 'custom_command'}
        data = {k: v for k, v in data.items() if k in allowed_fields}
        return cls(**data)

    def get_launch_command(self) -> str:
        """Generate the shell command to launch this game."""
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

            # If using Proton for Windows games
            if self.proton_prefix and self.proton_version:
                proton_path = self._find_proton_path()
                steam_path = self._find_steam_install_path()
                if proton_path and steam_path:
                    return (
                        f'cd "{exe_dir}" && '
                        f'STEAM_COMPAT_CLIENT_INSTALL_PATH="{steam_path}" '
                        f'STEAM_COMPAT_DATA_PATH="{self.proton_prefix}" '
                        f'"{proton_path}" run "./{exe_name}"'
                    )
                elif proton_path:
                    # No Steam found, try anyway (may fail)
                    log.warning("Steam installation not found, Proton may not work")
                    return f'cd "{exe_dir}" && STEAM_COMPAT_DATA_PATH="{self.proton_prefix}" "{proton_path}" run "./{exe_name}"'
                else:
                    # Fallback: try using wine from the prefix
                    return f'cd "{exe_dir}" && WINEPREFIX="{self.proton_prefix}/pfx" wine "./{exe_name}"'

            # Native Linux executable
            return f'cd "{exe_dir}" && "./{exe_name}"'

        elif self.launch_type == LaunchType.CUSTOM:
            if not self.custom_command:
                raise ValueError("Custom command not set")
            return self.custom_command

        raise ValueError(f"Unknown launch type: {self.launch_type}")

    def _find_proton_path(self) -> Optional[str]:
        """Find the Proton executable path."""
        if not self.proton_version:
            return None

        # Common Proton locations
        steam_root = Path.home() / ".steam" / "steam"

        search_paths = [
            steam_root / "steamapps" / "common",
            steam_root / "compatibilitytools.d",
            Path.home() / ".steam" / "root" / "compatibilitytools.d",
            Path("/usr/share/steam/compatibilitytools.d"),  # System-wide (e.g., CachyOS)
        ]

        for base_path in search_paths:
            if not base_path.exists():
                continue

            # Look for exact match or partial match
            for proton_dir in base_path.iterdir():
                if self.proton_version.lower() in proton_dir.name.lower():
                    proton_exe = proton_dir / "proton"
                    if proton_exe.exists():
                        return str(proton_exe)

        return None

    @staticmethod
    def _find_steam_install_path() -> Optional[str]:
        """Find the Steam installation path."""
        search_paths = [
            Path.home() / ".local" / "share" / "Steam",
            Path.home() / ".steam" / "steam",
            Path.home() / ".steam" / "root",
        ]
        for path in search_paths:
            if path.exists() and (path / "steam.sh").exists():
                return str(path)
        # Fallback: return first existing path even without steam.sh
        for path in search_paths:
            if path.exists():
                return str(path)
        return None


class GameConfigManager:
    """Manages per-game launch configurations."""

    def __init__(self):
        self._config_file = get_config_dir() / "game_configs.json"
        self._configs: dict[str, GameLaunchConfig] = {}
        self._load()

    def _load(self):
        """Load configs from disk."""
        if self._config_file.exists():
            try:
                with open(self._config_file) as f:
                    data = json.load(f)
                for normalized_title, config_data in data.items():
                    try:
                        self._configs[normalized_title] = GameLaunchConfig.from_dict(config_data)
                    except (KeyError, ValueError) as e:
                        log.warning(f"Invalid config for {normalized_title}: {e}")
            except json.JSONDecodeError as e:
                log.error(f"Failed to load game configs: {e}")

    def _save(self):
        """Save configs to disk."""
        data = {
            title: config.to_dict()
            for title, config in self._configs.items()
        }
        with open(self._config_file, "w") as f:
            json.dump(data, f, indent=2)

    def get_config(self, normalized_title: str) -> Optional[GameLaunchConfig]:
        """Get launch config for a game by its normalized title."""
        return self._configs.get(normalized_title)

    def set_config(self, normalized_title: str, config: GameLaunchConfig):
        """Set launch config for a game."""
        self._configs[normalized_title] = config
        self._save()
        log.info(f"Saved config for: {normalized_title}")

    def remove_config(self, normalized_title: str):
        """Remove launch config for a game."""
        if normalized_title in self._configs:
            del self._configs[normalized_title]
            self._save()
            log.info(f"Removed config for: {normalized_title}")

    def has_config(self, normalized_title: str) -> bool:
        """Check if a game has a launch config."""
        return normalized_title in self._configs

    def get_all_configured_games(self) -> list[str]:
        """Get list of all configured game normalized titles."""
        return list(self._configs.keys())
