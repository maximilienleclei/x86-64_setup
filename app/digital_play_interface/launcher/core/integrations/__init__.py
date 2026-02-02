"""External integrations - Ludusavi, Nextcloud, game links, and game configs."""

from .ludusavi import LudusaviManager, BackupInfo, OperationResult
from .nextcloud import NextcloudMonitor, SyncStatus
from .game_links import GameLink, GameLinksManager
from .game_config import GameLaunchConfig, GameConfigManager, LaunchType

__all__ = [
    # Ludusavi
    "LudusaviManager",
    "BackupInfo",
    "OperationResult",
    # Nextcloud
    "NextcloudMonitor",
    "SyncStatus",
    # Game links
    "GameLink",
    "GameLinksManager",
    # Game config
    "GameLaunchConfig",
    "GameConfigManager",
    "LaunchType",
]
