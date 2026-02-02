"""Core modules for the launcher.

This package is organized into subdirectories:
- data/: Models, database, config, sources, cover art
- integrations/: Ludusavi, Nextcloud, game links, game config
- input/: Gamepad, navigation, game monitor
- process/: Game process management
- save_sessions/: Cross-machine sync conflict detection
- scrapers/: Game rankings scrapers
"""

# Re-export commonly used items for backward compatibility
from .data import (
    Game,
    Ranking,
    Source,
    SOURCES,
    get_source,
    get_source_color,
    get_source_name,
    get_all_sources,
    LauncherDB,
    Config,
    get_config_dir,
    get_art_dir,
    get_covers_dir,
    get_icons_dir,
    get_logos_dir,
    CoverArtManager,
)

from .integrations import (
    LudusaviManager,
    BackupInfo,
    OperationResult,
    NextcloudMonitor,
    SyncStatus,
    GameLink,
    GameLinksManager,
    GameLaunchConfig,
    GameConfigManager,
    LaunchType,
)

from .input import (
    GamepadManager,
    GamepadAction,
    SDL2_AVAILABLE,
    GameMonitor,
    EVDEV_AVAILABLE,
    NavigationManager,
    FocusPanel,
)

from .process import (
    ProcessManager,
    GameProcess,
    LaunchConfig,
)

from .save_sessions import (
    SyncState,
    SaveSession,
    ConflictInfo,
    SessionTree,
    CurrentSessionInfo,
    SessionManager,
    sanitize_game_title,
    get_machine_id,
    get_machine_name,
)
