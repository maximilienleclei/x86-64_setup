"""Game and Ranking dataclasses for the UI."""

from dataclasses import dataclass, field


@dataclass
class Ranking:
    """A single ranking entry."""

    source: str
    curr_rank: int
    prev_rank: int | None = None

    @property
    def rank(self) -> int:
        return self.curr_rank

    @property
    def change(self) -> int | None:
        """Rank change (positive = improved, negative = dropped)."""
        if self.prev_rank is None:
            return None
        return self.prev_rank - self.curr_rank


@dataclass
class Game:
    """Game with rankings from multiple sources."""

    id: int
    title: str
    normalized_title: str
    rankings: list[Ranking] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)

    @property
    def source_ids(self) -> set[str]:
        return {r.source for r in self.rankings}

    @property
    def source_count(self) -> int:
        return len(self.rankings)

    @property
    def best_rank(self) -> int:
        if not self.rankings:
            return 9999
        return min(r.curr_rank for r in self.rankings)

    def get_ranking(self, source_id: str) -> Ranking | None:
        for r in self.rankings:
            if r.source == source_id:
                return r
        return None
