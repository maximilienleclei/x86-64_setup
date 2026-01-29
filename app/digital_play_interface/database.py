"""SQLite database for tracking game rankings over time."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

DB_FILE = Path(__file__).parent / "games.db"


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

        CREATE TABLE IF NOT EXISTS scrape_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            is_current INTEGER DEFAULT 0,
            is_previous INTEGER DEFAULT 0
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
            scrape_run_id INTEGER NOT NULL,
            FOREIGN KEY (game_id) REFERENCES games(id),
            FOREIGN KEY (scrape_run_id) REFERENCES scrape_runs(id),
            UNIQUE(game_id, source, scrape_run_id)
        );

        CREATE INDEX IF NOT EXISTS idx_rankings_game ON rankings(game_id);
        CREATE INDEX IF NOT EXISTS idx_rankings_source ON rankings(source);
        CREATE INDEX IF NOT EXISTS idx_rankings_run ON rankings(scrape_run_id);
        CREATE INDEX IF NOT EXISTS idx_games_normalized ON games(normalized_title);
    """)

    conn.commit()
    return conn


def start_scrape_run(conn: sqlite3.Connection) -> int:
    """
    Start a new scrape run. Creates a pending run (not yet current).
    Call finalize_scrape_run() after successful scrape to make it current.
    Returns the new scrape_run_id.
    """
    cursor = conn.cursor()

    timestamp = datetime.now().isoformat()
    cursor.execute("INSERT INTO scrape_runs (timestamp, is_current, is_previous) VALUES (?, 0, 0)", (timestamp,))
    run_id = cursor.lastrowid

    conn.commit()
    return run_id


def finalize_scrape_run(conn: sqlite3.Connection, run_id: int):
    """
    Finalize a scrape run after successful completion.
    Rotates current -> previous, deletes old previous, marks this run as current.
    """
    cursor = conn.cursor()

    # Get current and previous run ids
    cursor.execute("SELECT id FROM scrape_runs WHERE is_current = 1")
    current_row = cursor.fetchone()
    cursor.execute("SELECT id FROM scrape_runs WHERE is_previous = 1")
    previous_row = cursor.fetchone()

    # Delete old previous run and its rankings
    if previous_row:
        cursor.execute("DELETE FROM rankings WHERE scrape_run_id = ?", (previous_row['id'],))
        cursor.execute("DELETE FROM scrape_runs WHERE id = ?", (previous_row['id'],))

    # Move current to previous
    if current_row:
        cursor.execute("UPDATE scrape_runs SET is_current = 0, is_previous = 1 WHERE id = ?",
                      (current_row['id'],))

    # Mark new run as current
    cursor.execute("UPDATE scrape_runs SET is_current = 1 WHERE id = ?", (run_id,))

    # Delete any orphaned runs (not current, not previous, not the new one)
    cursor.execute("""
        DELETE FROM rankings WHERE scrape_run_id IN (
            SELECT id FROM scrape_runs WHERE is_current = 0 AND is_previous = 0
        )
    """)
    cursor.execute("DELETE FROM scrape_runs WHERE is_current = 0 AND is_previous = 0")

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
    scrape_run_id: int,
    rating: float | None = None,
    plays: int | None = None,
    copies_sold: int | None = None,
    revenue: int | None = None
):
    """Add a ranking entry for a game."""
    conn.execute("""
        INSERT OR REPLACE INTO rankings (game_id, source, rank, rating, plays, copies_sold, revenue, scrape_run_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (game_id, source, rank, rating, plays, copies_sold, revenue, scrape_run_id))
    conn.commit()


def get_ranking_changes(conn: sqlite3.Connection, source: str | None = None) -> list[RankingChange]:
    """
    Get ranking changes between previous and current scrape runs.
    Optionally filter by source.
    """
    cursor = conn.cursor()

    # Get current and previous run IDs
    cursor.execute("SELECT id FROM scrape_runs WHERE is_current = 1")
    current_row = cursor.fetchone()
    cursor.execute("SELECT id FROM scrape_runs WHERE is_previous = 1")
    previous_row = cursor.fetchone()

    if not current_row:
        return []

    current_run_id = current_row['id']
    previous_run_id = previous_row['id'] if previous_row else None

    source_filter = "AND r.source = ?" if source else ""
    params_current = [current_run_id] + ([source] if source else [])
    params_previous = [previous_run_id] + ([source] if source else []) if previous_run_id else []

    # Get current rankings
    cursor.execute(f"""
        SELECT g.title, r.source, r.rank
        FROM rankings r
        JOIN games g ON r.game_id = g.id
        WHERE r.scrape_run_id = ? {source_filter}
    """, params_current)
    current_rankings = {(row['title'], row['source']): row['rank'] for row in cursor.fetchall()}

    # Get previous rankings
    previous_rankings = {}
    if previous_run_id:
        cursor.execute(f"""
            SELECT g.title, r.source, r.rank
            FROM rankings r
            JOIN games g ON r.game_id = g.id
            WHERE r.scrape_run_id = ? {source_filter}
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
        SELECT g.title, g.normalized_title, r.source, r.rank, r.rating, r.plays
        FROM rankings r
        JOIN games g ON r.game_id = g.id
        JOIN scrape_runs sr ON r.scrape_run_id = sr.id
        WHERE sr.is_current = 1 {source_filter}
        ORDER BY r.source, r.rank
    """, params)

    return [dict(row) for row in cursor.fetchall()]


def get_game_history(conn: sqlite3.Connection, normalized_title: str) -> list[dict]:
    """Get ranking history for a specific game across all scrape runs."""
    cursor = conn.cursor()

    cursor.execute("""
        SELECT sr.timestamp, r.source, r.rank, r.rating, r.plays,
               sr.is_current, sr.is_previous
        FROM rankings r
        JOIN games g ON r.game_id = g.id
        JOIN scrape_runs sr ON r.scrape_run_id = sr.id
        WHERE g.normalized_title = ?
        ORDER BY sr.timestamp DESC, r.source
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

    cursor.execute("SELECT COUNT(*) as count FROM scrape_runs")
    print(f"Scrape runs: {cursor.fetchone()['count']}")

    conn.close()
