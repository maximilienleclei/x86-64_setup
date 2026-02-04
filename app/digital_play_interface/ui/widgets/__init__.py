"""UI widgets package."""

from .ludusavi_status import LudusaviStatus, LudusaviStatusIndicator
from .nextcloud_status import NextcloudStatusIndicator
from .rank_table import RankingsTable
from .hero import HeroWidget
from .links import GameLinksSection
from .sidebar import Sidebar
from .detail import GameDetail
from .card import GameCard, CoverWidget, SourceDotsWidget
from .grid import GameGrid
from .legend import SourceLegend

__all__ = [
    "LudusaviStatus",
    "LudusaviStatusIndicator",
    "NextcloudStatusIndicator",
    "RankingsTable",
    "HeroWidget",
    "GameLinksSection",
    "Sidebar",
    "GameDetail",
    "GameCard",
    "CoverWidget",
    "SourceDotsWidget",
    "GameGrid",
    "SourceLegend",
]
