"""Data layer - models, database access, configuration, and art loading."""

from .models import Game, Ranking, Source
from .source_metadata import (
    SOURCES,
    get_source,
    get_source_color,
    get_source_name,
    get_all_sources,
)
from .game_database import LauncherDB
from .launcher_config import (
    Config,
    get_config_dir,
    get_art_dir,
    get_covers_dir,
    get_icons_dir,
    get_logos_dir,
)
from .cover_art import CoverArtManager

__all__ = [
    # Models
    "Game",
    "Ranking",
    "Source",
    # Source metadata
    "SOURCES",
    "get_source",
    "get_source_color",
    "get_source_name",
    "get_all_sources",
    # Database
    "LauncherDB",
    # Config
    "Config",
    "get_config_dir",
    "get_art_dir",
    "get_covers_dir",
    "get_icons_dir",
    "get_logos_dir",
    # Cover art
    "CoverArtManager",
]
