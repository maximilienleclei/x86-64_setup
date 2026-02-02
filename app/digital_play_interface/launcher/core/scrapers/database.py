"""SQLite database for tracking game rankings over time."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

# Data directory (relative to project root)
DATA_DIR = Path(__file__).parent.parent.parent.parent / "data"
DB_FILE = DATA_DIR / "games.db"


@dataclass
class RankingChange:
    """Represents a change in ranking between scrapes."""
    game_title: str
    source: str
    old_rank: int | None
    new_rank: int | None

    @property
    def direction(self) -> str:
        if self.old_rank is None:
            return "new"
        if self.new_rank is None:
            return "removed"
        if self.new_rank < self.old_rank:
            return "up"
        if self.new_rank > self.old_rank:
            return "down"
        return "same"

    @property
    def change_amount(self) -> int | None:
        if self.old_rank is None or self.new_rank is None:
            return None
        return self.old_rank - self.new_rank  # positive = moved up


def init_db(db_path: Path = DB_FILE) -> sqlite3.Connection:
    """Initialize the database with schema."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    conn.executescript("""
        CREATE TABLE IF NOT EXISTS games (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            normalized_title TEXT NOT NULL UNIQUE
        );

        CREATE TABLE IF NOT EXISTS rankings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            game_id INTEGER NOT NULL,
            source TEXT NOT NULL,
            rank INTEGER NOT NULL,
            rating REAL,
            plays INTEGER,
            copies_sold INTEGER,
            revenue INTEGER,
            is_current INTEGER DEFAULT 1,
            scraped_at TEXT NOT NULL,
            FOREIGN KEY (game_id) REFERENCES games(id),
            UNIQUE(game_id, source, is_current)
        );

        CREATE INDEX IF NOT EXISTS idx_rankings_game ON rankings(game_id);
        CREATE INDEX IF NOT EXISTS idx_rankings_source ON rankings(source);
        CREATE INDEX IF NOT EXISTS idx_rankings_current ON rankings(is_current);
        CREATE INDEX IF NOT EXISTS idx_games_normalized ON games(normalized_title);
    """)

    conn.commit()
    return conn


def rotate_source(conn: sqlite3.Connection, source: str):
    """
    Rotate rankings for a specific source: delete previous, move current to previous.
    Call this before adding new rankings for a source.
    """
    cursor = conn.cursor()

    # Delete previous rankings for this source
    cursor.execute("DELETE FROM rankings WHERE source = ? AND is_current = 0", (source,))

    # Move current to previous for this source
    cursor.execute("UPDATE rankings SET is_current = 0 WHERE source = ? AND is_current = 1", (source,))

    conn.commit()


def get_or_create_game(conn: sqlite3.Connection, title: str, normalized_title: str) -> int:
    """Get existing game ID or create new game. Returns game_id."""
    cursor = conn.cursor()

    cursor.execute("SELECT id FROM games WHERE normalized_title = ?", (normalized_title,))
    row = cursor.fetchone()

    if row:
        return row['id']

    cursor.execute("INSERT INTO games (title, normalized_title) VALUES (?, ?)",
                  (title, normalized_title))
    conn.commit()
    return cursor.lastrowid


def add_ranking(
    conn: sqlite3.Connection,
    game_id: int,
    source: str,
    rank: int,
    rating: float | None = None,
    plays: int | None = None,
    copies_sold: int | None = None,
    revenue: int | None = None
):
    """Add a ranking entry for a game (always as current)."""
    timestamp = datetime.now().isoformat()
    conn.execute("""
        INSERT OR REPLACE INTO rankings (game_id, source, rank, rating, plays, copies_sold, revenue, is_current, scraped_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
    """, (game_id, source, rank, rating, plays, copies_sold, revenue, timestamp))
    conn.commit()


def get_ranking_changes(conn: sqlite3.Connection, source: str | None = None) -> list[RankingChange]:
    """
    Get ranking changes between previous and current for specified source(s).
    """
    cursor = conn.cursor()

    source_filter = "AND r.source = ?" if source else ""

    # Get current rankings
    params_current = [source] if source else []
    cursor.execute(f"""
        SELECT g.title, r.source, r.rank
        FROM rankings r
        JOIN games g ON r.game_id = g.id
        WHERE r.is_current = 1 {source_filter}
    """, params_current)
    current_rankings = {(row['title'], row['source']): row['rank'] for row in cursor.fetchall()}

    # Get previous rankings
    params_previous = [source] if source else []
    cursor.execute(f"""
        SELECT g.title, r.source, r.rank
        FROM rankings r
        JOIN games g ON r.game_id = g.id
        WHERE r.is_current = 0 {source_filter}
    """, params_previous)
    previous_rankings = {(row['title'], row['source']): row['rank'] for row in cursor.fetchall()}

    # Calculate changes
    changes = []
    all_keys = set(current_rankings.keys()) | set(previous_rankings.keys())

    for title, src in all_keys:
        old_rank = previous_rankings.get((title, src))
        new_rank = current_rankings.get((title, src))

        if old_rank != new_rank:
            changes.append(RankingChange(
                game_title=title,
                source=src,
                old_rank=old_rank,
                new_rank=new_rank
            ))

    # Sort by change magnitude
    changes.sort(key=lambda c: (
        0 if c.direction == "new" else 1,
        -(c.change_amount or 0) if c.change_amount else 0
    ))

    return changes


def get_current_rankings(conn: sqlite3.Connection, source: str | None = None) -> list[dict]:
    """Get all current rankings, optionally filtered by source."""
    cursor = conn.cursor()

    source_filter = "AND r.source = ?" if source else ""
    params = [source] if source else []

    cursor.execute(f"""
        SELECT g.title, g.normalized_title, r.source, r.rank, r.rating, r.plays, r.scraped_at
        FROM rankings r
        JOIN games g ON r.game_id = g.id
        WHERE r.is_current = 1 {source_filter}
        ORDER BY r.source, r.rank
    """, params)

    return [dict(row) for row in cursor.fetchall()]


def get_sources_summary(conn: sqlite3.Connection) -> list[dict]:
    """Get summary of all sources with their current game counts and last scraped time."""
    cursor = conn.cursor()

    cursor.execute("""
        SELECT source,
               COUNT(*) as game_count,
               MAX(scraped_at) as last_scraped
        FROM rankings
        WHERE is_current = 1
        GROUP BY source
        ORDER BY source
    """)

    return [dict(row) for row in cursor.fetchall()]


def get_game_rankings(conn: sqlite3.Connection, normalized_title: str) -> list[dict]:
    """Get current rankings for a specific game across all sources."""
    cursor = conn.cursor()

    cursor.execute("""
        SELECT r.source, r.rank, r.rating, r.plays, r.copies_sold, r.revenue, r.scraped_at
        FROM rankings r
        JOIN games g ON r.game_id = g.id
        WHERE g.normalized_title = ? AND r.is_current = 1
        ORDER BY r.source
    """, (normalized_title,))

    return [dict(row) for row in cursor.fetchall()]


if __name__ == "__main__":
    # Quick test
    conn = init_db()
    print(f"Database initialized at {DB_FILE}")

    # Show some stats
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) as count FROM games")
    print(f"Games in database: {cursor.fetchone()['count']}")

    cursor.execute("SELECT COUNT(*) as count FROM rankings WHERE is_current = 1")
    print(f"Current rankings: {cursor.fetchone()['count']}")

    print("\nSources:")
    for src in get_sources_summary(conn):
        print(f"  {src['source']}: {src['game_count']} games (last: {src['last_scraped']})")

    conn.close()
