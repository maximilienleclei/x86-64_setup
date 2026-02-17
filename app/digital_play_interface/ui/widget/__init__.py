"""UI widgets package."""

from .ludusavi_status import LudusaviStatus, LudusaviStatusIndicator
from .nextcloud_status import NextcloudStatusIndicator
from .rank_table import RankingsTable
from .hero import HeroWidget
from .sidebar import Sidebar, FILTER_SEPARATOR_PREFIX
from .detail import GameDetail
from .legend import SourceLegend

__all__ = [
    "LudusaviStatus",
    "LudusaviStatusIndicator",
    "NextcloudStatusIndicator",
    "RankingsTable",
    "HeroWidget",
    "Sidebar",
    "GameDetail",
    "SourceLegend",
]
