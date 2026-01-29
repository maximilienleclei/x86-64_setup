"""Data models for the launcher."""

from dataclasses import dataclass, field


@dataclass
class Source:
    """A ranking source (e.g., steamdb_rating, grouvee)."""
    source_id: str
    name: str
    color: str


@dataclass
class Ranking:
    """A game's ranking in a specific source."""
    source_id: str
    rank: int
    rating: float | None = None
    plays: int | None = None
    copies_sold: int | None = None
    revenue: int | None = None
    scraped_at: str | None = None


@dataclass
class Game:
    """A game with its rankings across sources."""
    id: int
    title: str
    normalized_title: str
    rankings: list[Ranking] = field(default_factory=list)
    cover_path: str | None = None

    @property
    def source_count(self) -> int:
        """Number of sources this game appears in."""
        return len(self.rankings)

    @property
    def source_ids(self) -> set[str]:
        """Set of source IDs this game appears in."""
        return {r.source_id for r in self.rankings}

    @property
    def best_rank(self) -> int:
        """Best (lowest) rank across all sources."""
        if not self.rankings:
            return 999
        return min(r.rank for r in self.rankings)

    @property
    def average_rank(self) -> float:
        """Average rank across all sources."""
        if not self.rankings:
            return 999.0
        return sum(r.rank for r in self.rankings) / len(self.rankings)

    def get_ranking(self, source_id: str) -> Ranking | None:
        """Get ranking for a specific source."""
        for r in self.rankings:
            if r.source_id == source_id:
                return r
        return None
