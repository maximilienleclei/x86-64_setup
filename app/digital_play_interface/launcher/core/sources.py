"""Source registry - maps source IDs to colors and names."""

from .models import Source


# Source definitions pulled from scrapers
# Each source has: id, display name, color
SOURCES: dict[str, Source] = {
    "backloggd_rating": Source(
        source_id="backloggd_rating",
        name="Backloggd (Rating)",
        color="#FF6B6B",  # Coral red
    ),
    "backloggd_popularity": Source(
        source_id="backloggd_popularity",
        name="Backloggd (Popularity)",
        color="#FF8E8E",  # Light coral
    ),
    "gamalytic_popularity": Source(
        source_id="gamalytic_popularity",
        name="Gamalytic (Popularity)",
        color="#4ECDC4",  # Teal
    ),
    "gamalytic_revenue": Source(
        source_id="gamalytic_revenue",
        name="Gamalytic (Revenue)",
        color="#45B7AA",  # Dark teal
    ),
    "grouvee": Source(
        source_id="grouvee",
        name="Grouvee Top 250",
        color="#9B59B6",  # Purple
    ),
    "hltb_completed": Source(
        source_id="hltb_completed",
        name="HLTB (Completed)",
        color="#3498DB",  # Blue
    ),
    "hltb_reviews": Source(
        source_id="hltb_reviews",
        name="HLTB (Reviews)",
        color="#5DADE2",  # Light blue
    ),
    "hltb_rating": Source(
        source_id="hltb_rating",
        name="HLTB (Rating)",
        color="#2980B9",  # Dark blue
    ),
    "steamdb_rating": Source(
        source_id="steamdb_rating",
        name="SteamDB (Rating)",
        color="#F39C12",  # Orange
    ),
    "steamdb_reviews": Source(
        source_id="steamdb_reviews",
        name="SteamDB (Reviews)",
        color="#E67E22",  # Dark orange
    ),
    "steamdb_peak": Source(
        source_id="steamdb_peak",
        name="SteamDB (Peak Players)",
        color="#D35400",  # Burnt orange
    ),
    "steam250_top250": Source(
        source_id="steam250_top250",
        name="Steam250 Top 250",
        color="#2ECC71",  # Green
    ),
    "steam250_reviews": Source(
        source_id="steam250_reviews",
        name="Steam250 (Reviews)",
        color="#27AE60",  # Dark green
    ),
    "wikipedia_bestselling": Source(
        source_id="wikipedia_bestselling",
        name="Wikipedia (Best Selling)",
        color="#E74C3C",  # Red
    ),
}


def get_source(source_id: str) -> Source:
    """Get source info by ID, with fallback for unknown sources."""
    if source_id in SOURCES:
        return SOURCES[source_id]
    # Fallback for unknown sources
    return Source(
        source_id=source_id,
        name=source_id.replace("_", " ").title(),
        color="#888888",
    )


def get_source_color(source_id: str) -> str:
    """Get color for a source ID."""
    return get_source(source_id).color


def get_source_name(source_id: str) -> str:
    """Get display name for a source ID."""
    return get_source(source_id).name


def get_all_sources() -> list[Source]:
    """Get all known sources."""
    return list(SOURCES.values())
