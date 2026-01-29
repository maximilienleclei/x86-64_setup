"""Per-game launch configuration management."""

import json
import logging
from dataclasses import dataclass, asdict
from enum import Enum
from pathlib import Path
from typing import Optional

from .config import get_config_dir

log = logging.getLogger("launcher.game_config")


class LaunchType(Enum):
    """Type of game launcher/source."""
    STEAM = "steam"
    FLATPAK = "flatpak"
    EXECUTABLE = "executable"
    CUSTOM = "custom"


@dataclass
class GameLaunchConfig:
    """Configuration for launching a specific game."""
    launch_type: LaunchType
    # Steam
    steam_app_id: Optional[int] = None
    # Flatpak
    flatpak_app_id: Optional[str] = None
    # Executable
    executable_path: Optional[str] = None
    proton_prefix: Optional[str] = None  # Path to Proton prefix for Windows games
    proton_version: Optional[str] = None  # e.g., "Proton 8.0", "GE-Proton8-25"
    # Custom command
    custom_command: Optional[str] = None
    # Common
    working_directory: Optional[str] = None
    environment: Optional[dict[str, str]] = None
    use_gamescope: bool = False
    gamescope_args: Optional[list[str]] = None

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
        return cls(**data)

    def get_launch_command(self) -> str:
        """Generate the shell command to launch this game."""
        if self.launch_type == LaunchType.STEAM:
            if not self.steam_app_id:
                raise ValueError("Steam app ID not set")
            return f"steam steam://rungameid/{self.steam_app_id}"

        elif self.launch_type == LaunchType.FLATPAK:
            if not self.flatpak_app_id:
                raise ValueError("Flatpak app ID not set")
            return f"flatpak run {self.flatpak_app_id}"

        elif self.launch_type == LaunchType.EXECUTABLE:
            if not self.executable_path:
                raise ValueError("Executable path not set")

            exe_path = self.executable_path

            # If using Proton for Windows games
            if self.proton_prefix and self.proton_version:
                # Use proton run with the specified prefix
                proton_path = self._find_proton_path()
                if proton_path:
                    return f'STEAM_COMPAT_DATA_PATH="{self.proton_prefix}" "{proton_path}" run "{exe_path}"'
                else:
                    # Fallback: try using wine from the prefix
                    wine_path = Path(self.proton_prefix) / "pfx" / "drive_c" / "windows" / "system32"
                    return f'WINEPREFIX="{self.proton_prefix}/pfx" wine "{exe_path}"'

            # Native Linux executable
            return f'"{exe_path}"'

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
        flatpak_steam = Path.home() / ".var" / "app" / "com.valvesoftware.Steam" / ".steam" / "steam"

        search_paths = [
            steam_root / "steamapps" / "common",
            steam_root / "compatibilitytools.d",
            flatpak_steam / "steamapps" / "common",
            flatpak_steam / "compatibilitytools.d",
            Path.home() / ".steam" / "root" / "compatibilitytools.d",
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
