"""Database access for the launcher."""

import logging
import sqlite3
from pathlib import Path

from .models import Game, Ranking

log = logging.getLogger("launcher.database")

# Default database path (in data/ folder at project root)
DEFAULT_DB_PATH = Path(__file__).parent.parent.parent.parent / "data" / "games.db"


class LauncherDB:
    """Read-only database access for the launcher."""

    def __init__(self, db_path: Path = DEFAULT_DB_PATH):
        self.db_path = db_path
        self._conn: sqlite3.Connection | None = None
        log.debug(f"LauncherDB: initialized with path {db_path}")

    @property
    def conn(self) -> sqlite3.Connection:
        """Get database connection (lazy initialization)."""
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def close(self):
        """Close database connection."""
        if self._conn:
            self._conn.close()
            self._conn = None

    def get_all_games(self) -> list[Game]:
        """Get all games with their current rankings."""
        log.debug("LauncherDB.get_all_games: fetching all games")
        cursor = self.conn.cursor()

        # Get all games
        cursor.execute("SELECT id, title, normalized_title FROM games ORDER BY title")
        games_data = cursor.fetchall()
        log.debug(f"LauncherDB.get_all_games: found {len(games_data)} games in DB")

        # Get all current rankings
        cursor.execute("""
            SELECT game_id, source, rank, rating, plays, copies_sold, revenue, scraped_at
            FROM rankings
            WHERE is_current = 1
        """)
        rankings_data = cursor.fetchall()
        log.debug(f"LauncherDB.get_all_games: found {len(rankings_data)} rankings")

        # Build rankings lookup by game_id
        rankings_by_game: dict[int, list[Ranking]] = {}
        for row in rankings_data:
            game_id = row["game_id"]
            ranking = Ranking(
                source_id=row["source"],
                rank=row["rank"],
                rating=row["rating"],
                plays=row["plays"],
                copies_sold=row["copies_sold"],
                revenue=row["revenue"],
                scraped_at=row["scraped_at"],
            )
            if game_id not in rankings_by_game:
                rankings_by_game[game_id] = []
            rankings_by_game[game_id].append(ranking)

        # Build game objects
        games = []
        for row in games_data:
            game_id = row["id"]
            rankings = rankings_by_game.get(game_id, [])

            # Only include games that have at least one ranking
            if rankings:
                games.append(Game(
                    id=game_id,
                    title=row["title"],
                    normalized_title=row["normalized_title"],
                    rankings=rankings,
                ))

        log.info(f"LauncherDB.get_all_games: returning {len(games)} games with rankings")
        return games

    def get_game_by_id(self, game_id: int) -> Game | None:
        """Get a specific game by ID."""
        cursor = self.conn.cursor()

        cursor.execute(
            "SELECT id, title, normalized_title FROM games WHERE id = ?",
            (game_id,)
        )
        row = cursor.fetchone()

        if not row:
            return None

        # Get rankings
        cursor.execute("""
            SELECT source, rank, rating, plays, copies_sold, revenue, scraped_at
            FROM rankings
            WHERE game_id = ? AND is_current = 1
        """, (game_id,))

        rankings = [
            Ranking(
                source_id=r["source"],
                rank=r["rank"],
                rating=r["rating"],
                plays=r["plays"],
                copies_sold=r["copies_sold"],
                revenue=r["revenue"],
                scraped_at=r["scraped_at"],
            )
            for r in cursor.fetchall()
        ]

        return Game(
            id=row["id"],
            title=row["title"],
            normalized_title=row["normalized_title"],
            rankings=rankings,
        )

    def get_sources(self) -> list[str]:
        """Get list of all source IDs with current rankings."""
        cursor = self.conn.cursor()
        cursor.execute("""
            SELECT DISTINCT source FROM rankings WHERE is_current = 1 ORDER BY source
        """)
        return [row["source"] for row in cursor.fetchall()]

    def get_source_stats(self) -> dict[str, int]:
        """Get game count per source."""
        cursor = self.conn.cursor()
        cursor.execute("""
            SELECT source, COUNT(*) as count
            FROM rankings
            WHERE is_current = 1
            GROUP BY source
        """)
        return {row["source"]: row["count"] for row in cursor.fetchall()}

    def search_games(self, query: str) -> list[Game]:
        """Search games by title."""
        if not query.strip():
            return self.get_all_games()

        cursor = self.conn.cursor()
        search_pattern = f"%{query.lower()}%"

        cursor.execute("""
            SELECT id, title, normalized_title
            FROM games
            WHERE normalized_title LIKE ?
            ORDER BY title
        """, (search_pattern,))

        games_data = cursor.fetchall()
        game_ids = [row["id"] for row in games_data]

        if not game_ids:
            return []

        # Get rankings for matched games
        placeholders = ",".join("?" * len(game_ids))
        cursor.execute(f"""
            SELECT game_id, source, rank, rating, plays, copies_sold, revenue, scraped_at
            FROM rankings
            WHERE game_id IN ({placeholders}) AND is_current = 1
        """, game_ids)

        rankings_by_game: dict[int, list[Ranking]] = {}
        for row in cursor.fetchall():
            game_id = row["game_id"]
            ranking = Ranking(
                source_id=row["source"],
                rank=row["rank"],
                rating=row["rating"],
                plays=row["plays"],
                copies_sold=row["copies_sold"],
                revenue=row["revenue"],
                scraped_at=row["scraped_at"],
            )
            if game_id not in rankings_by_game:
                rankings_by_game[game_id] = []
            rankings_by_game[game_id].append(ranking)

        # Build results
        games = []
        for row in games_data:
            game_id = row["id"]
            rankings = rankings_by_game.get(game_id, [])
            if rankings:
                games.append(Game(
                    id=game_id,
                    title=row["title"],
                    normalized_title=row["normalized_title"],
                    rankings=rankings,
                ))

        return games
