"""UI widgets package."""

from .ludusavi_status import LudusaviStatus, BackupSection
from .dropbox_status import DropboxStatusIndicator
from .rank_table import RankingsTable
from .hero import HeroWidget, HeroBackdrop
from .sidebar import Sidebar, FILTER_SEPARATOR_PREFIX
from .detail import GameDetail
from .legend import SourceLegend

__all__ = [
    "LudusaviStatus",
    "BackupSection",
    "DropboxStatusIndicator",
    "RankingsTable",
    "HeroWidget",
    "HeroBackdrop",
    "Sidebar",
    "GameDetail",
    "SourceLegend",
]
