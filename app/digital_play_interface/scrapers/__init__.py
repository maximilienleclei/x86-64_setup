"""Base scraper class and common utilities."""

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class ScrapedGame:
    """A game scraped from a source."""
    title: str
    rank: int
    rating: float | None = None
    plays: int | None = None
    copies_sold: int | None = None
    revenue: int | None = None
    extra: dict = field(default_factory=dict)


class BaseScraper(ABC):
    """Base class for all website scrapers."""

    # Override in subclasses
    SOURCE_ID: str = "unknown"
    SOURCE_NAME: str = "Unknown Source"
    SOURCE_COLOR: str = "#888888"

    def __init__(self, page, cache: dict | None = None):
        """
        Initialize scraper.

        Args:
            page: Playwright page object
            cache: Shared cache dict for storing fetched data
        """
        self.page = page
        self.cache = cache if cache is not None else {}

    @abstractmethod
    def scrape(self) -> list[ScrapedGame]:
        """
        Scrape games from this source.

        Returns:
            List of ScrapedGame objects, ordered by rank
        """
        pass

    def get_cache_key(self, key: str) -> str:
        """Get a namespaced cache key for this scraper."""
        return f"{self.SOURCE_ID}:{key}"

    def get_cached(self, key: str):
        """Get a value from cache."""
        return self.cache.get(self.get_cache_key(key))

    def set_cached(self, key: str, value):
        """Set a value in cache."""
        self.cache[self.get_cache_key(key)] = value


def roman_to_arabic(match: re.Match) -> str:
    """Convert a Roman numeral match to Arabic number."""
    roman = match.group(1).upper()
    roman_map = {
        'II': '2', 'III': '3', 'IV': '4', 'V': '5',
        'VI': '6', 'VII': '7', 'VIII': '8', 'IX': '9',
        'X': '10', 'XI': '11', 'XII': '12', 'XIII': '13',
        'XIV': '14', 'XV': '15', 'XVI': '16', 'XVII': '17',
        'XVIII': '18', 'XIX': '19', 'XX': '20',
    }
    return roman_map.get(roman, match.group(1))


def normalize_title(title: str) -> str:
    """Normalize game title for matching/deduplication."""
    # Normalize apostrophe variants (curly → straight)
    title = title.replace(''', "'").replace(''', "'")

    title = title.lower().strip()

    # Remove common edition suffixes
    title = re.sub(
        r'\s*[-:]\s*(definitive|complete|goty|game of the year|remastered|'
        r'enhanced|special|ultimate|deluxe|digital deluxe)\s*edition.*$',
        '', title, flags=re.I
    )

    # Remove parenthetical content at end (e.g., "(2020)")
    title = re.sub(r'\s*\([^)]*\)\s*$', '', title)

    # Remove trademark symbols
    title = re.sub(r'[™®©]', '', title)

    # Convert Roman numerals to Arabic (at word boundaries, skip standalone "I")
    # Match Roman numerals II-XX at word boundaries
    title = re.sub(
        r'\b(XX|XIX|XVIII|XVII|XVI|XV|XIV|XIII|XII|XI|X|IX|VIII|VII|VI|V|IV|III|II)\b',
        roman_to_arabic,
        title,
        flags=re.IGNORECASE
    )

    # Normalize whitespace
    title = re.sub(r'\s+', ' ', title)

    return title.strip()


def parse_count(text: str) -> int:
    """Parse count from text like '73K' or '1.2M' to integer."""
    text = text.strip().upper()
    multiplier = 1
    if text.endswith('K'):
        multiplier = 1000
        text = text[:-1]
    elif text.endswith('M'):
        multiplier = 1000000
        text = text[:-1]
    try:
        return int(float(text) * multiplier)
    except ValueError:
        return 0
