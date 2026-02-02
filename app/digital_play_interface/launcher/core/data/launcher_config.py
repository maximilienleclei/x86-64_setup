"""XDG-compliant configuration management."""

import json
from pathlib import Path


def get_config_dir() -> Path:
    """Get XDG config directory for the launcher."""
    xdg_config = Path.home() / ".config"
    config_dir = xdg_config / "video_games_launcher"
    config_dir.mkdir(parents=True, exist_ok=True)
    return config_dir


def get_art_dir() -> Path:
    """Get directory for art assets (in project folder)."""
    # Art stored in project folder, not XDG cache
    project_dir = Path(__file__).parent.parent.parent
    art_dir = project_dir / "art"
    art_dir.mkdir(parents=True, exist_ok=True)
    return art_dir


def get_covers_dir() -> Path:
    """Get directory for hero banners."""
    covers_dir = get_art_dir() / "covers"
    covers_dir.mkdir(parents=True, exist_ok=True)
    return covers_dir


def get_icons_dir() -> Path:
    """Get directory for game icons."""
    icons_dir = get_art_dir() / "icons"
    icons_dir.mkdir(parents=True, exist_ok=True)
    return icons_dir


def get_logos_dir() -> Path:
    """Get directory for game logos."""
    logos_dir = get_art_dir() / "logos"
    logos_dir.mkdir(parents=True, exist_ok=True)
    return logos_dir


class Config:
    """Launcher configuration."""

    def __init__(self):
        self.config_file = get_config_dir() / "config.json"
        self._data = self._load()

    def _load(self) -> dict:
        """Load config from disk."""
        if self.config_file.exists():
            with open(self.config_file) as f:
                return json.load(f)
        return self._defaults()

    def _defaults(self) -> dict:
        """Default configuration values."""
        return {
            "steamgriddb_api_key": "",
            "cover_size": {"width": 150, "height": 225},
            "grid_columns": 6,
            "sort_by": "source_count",
            "show_sidebar": True,
            "show_detail": True,
            # Ludusavi settings
            "ludusavi_backup_path": "~/Nextcloud/video_games/backups",
            "ludusavi_auto_backup": True,
            "ludusavi_restore_on_startup": True,
            # Launch settings
            "exit_after_launch": False,
        }

    def save(self):
        """Save config to disk."""
        with open(self.config_file, "w") as f:
            json.dump(self._data, f, indent=2)

    @property
    def steamgriddb_api_key(self) -> str:
        return self._data.get("steamgriddb_api_key", "")

    @steamgriddb_api_key.setter
    def steamgriddb_api_key(self, value: str):
        self._data["steamgriddb_api_key"] = value
        self.save()

    @property
    def cover_width(self) -> int:
        return self._data.get("cover_size", {}).get("width", 150)

    @property
    def cover_height(self) -> int:
        return self._data.get("cover_size", {}).get("height", 225)

    @property
    def grid_columns(self) -> int:
        return self._data.get("grid_columns", 6)

    @grid_columns.setter
    def grid_columns(self, value: int):
        self._data["grid_columns"] = value
        self.save()

    @property
    def sort_by(self) -> str:
        return self._data.get("sort_by", "source_count")

    @sort_by.setter
    def sort_by(self, value: str):
        self._data["sort_by"] = value
        self.save()

    # Ludusavi settings

    @property
    def ludusavi_backup_path(self) -> str:
        return self._data.get("ludusavi_backup_path", "~/Nextcloud/video_games/backups")

    @ludusavi_backup_path.setter
    def ludusavi_backup_path(self, value: str):
        self._data["ludusavi_backup_path"] = value
        self.save()

    @property
    def ludusavi_auto_backup(self) -> bool:
        return self._data.get("ludusavi_auto_backup", True)

    @ludusavi_auto_backup.setter
    def ludusavi_auto_backup(self, value: bool):
        self._data["ludusavi_auto_backup"] = value
        self.save()

    @property
    def ludusavi_restore_on_startup(self) -> bool:
        return self._data.get("ludusavi_restore_on_startup", True)

    @ludusavi_restore_on_startup.setter
    def ludusavi_restore_on_startup(self, value: bool):
        self._data["ludusavi_restore_on_startup"] = value
        self.save()

    # Launch settings

    @property
    def exit_after_launch(self) -> bool:
        """If True, launcher exits (via exec) when launching a game.

        This frees the launcher's memory while the game runs.
        Use with launcher-loop.sh to restart the launcher after the game exits.
        """
        return self._data.get("exit_after_launch", False)

    @exit_after_launch.setter
    def exit_after_launch(self, value: bool):
        self._data["exit_after_launch"] = value
        self.save()
