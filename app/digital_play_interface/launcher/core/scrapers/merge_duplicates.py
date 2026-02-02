#!/usr/bin/env python3
"""
Merge duplicate games based on aliases.json.

Run this after each scrape to consolidate duplicates.

aliases.json structure:
{
  "merges": {
    "source_normalized_title": "target_normalized_title"
  },
  "deletes": [
    "normalized_title_to_delete"
  ],
  "renames": {
    "normalized_title": "New Display Title"
  }
}

When merging rankings from the same source, cherry-picks the best values:
- rank: lowest (better position)
- rating: highest
- plays: highest
- copies_sold: highest
- revenue: highest
"""

import json
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "games.db"
ALIASES_PATH = Path(__file__).parent / "aliases.json"


def load_config() -> dict:
    """Load the config from aliases.json."""
    if not ALIASES_PATH.exists():
        return {"merges": {}, "deletes": [], "renames": {}}
    with open(ALIASES_PATH) as f:
        return json.load(f)


def delete_games(cur, deletes: list[str]):
    """Delete games by normalized title."""
    for normalized in deletes:
        cur.execute(
            "SELECT id, title FROM games WHERE normalized_title = ?",
            (normalized,)
        )
        game = cur.fetchone()
        if not game:
            print(f"  [DELETE] Not found: {normalized}")
            continue

        print(f"  [DELETE] Removing '{game['title']}'")
        cur.execute("DELETE FROM rankings WHERE game_id = ?", (game['id'],))
        cur.execute("DELETE FROM games WHERE id = ?", (game['id'],))


def merge_games(cur, merges: dict[str, str]):
    """Merge source games into target games."""
    for source_normalized, target_normalized in merges.items():
        # Find the source game
        cur.execute(
            "SELECT id, title FROM games WHERE normalized_title = ?",
            (source_normalized,)
        )
        source_game = cur.fetchone()
        if not source_game:
            print(f"  [MERGE] Source not found: {source_normalized}")
            continue

        # Find the target game
        cur.execute(
            "SELECT id, title FROM games WHERE normalized_title = ?",
            (target_normalized,)
        )
        target_game = cur.fetchone()

        if not target_game:
            # No target exists, just rename the source
            print(f"  [MERGE] No target, renaming '{source_game['title']}' -> normalized: {target_normalized}")
            cur.execute(
                "UPDATE games SET normalized_title = ? WHERE id = ?",
                (target_normalized, source_game['id'])
            )
            continue

        print(f"  [MERGE] '{source_game['title']}' -> '{target_game['title']}'")

        # Get all rankings from the source game
        cur.execute("SELECT * FROM rankings WHERE game_id = ?", (source_game['id'],))
        source_rankings = cur.fetchall()

        for src_ranking in source_rankings:
            source_id = src_ranking['source']
            is_current = src_ranking['is_current']

            # Check if target already has a ranking for this source
            cur.execute(
                """SELECT * FROM rankings
                   WHERE game_id = ? AND source = ? AND is_current = ?""",
                (target_game['id'], source_id, is_current)
            )
            existing = cur.fetchone()

            if existing:
                # Merge: take best values from both
                new_rank = min(
                    r for r in [existing['rank'], src_ranking['rank']] if r is not None
                )
                new_rating = max(
                    (r for r in [existing['rating'], src_ranking['rating']] if r is not None),
                    default=None
                )
                new_plays = max(
                    (r for r in [existing['plays'], src_ranking['plays']] if r is not None),
                    default=None
                )
                new_copies = max(
                    (r for r in [existing['copies_sold'], src_ranking['copies_sold']] if r is not None),
                    default=None
                )
                new_revenue = max(
                    (r for r in [existing['revenue'], src_ranking['revenue']] if r is not None),
                    default=None
                )

                print(f"    {source_id}: merge rank {existing['rank']}/{src_ranking['rank']} -> {new_rank}, "
                      f"rating {existing['rating']}/{src_ranking['rating']} -> {new_rating}")

                cur.execute(
                    """UPDATE rankings
                       SET rank = ?, rating = ?, plays = ?, copies_sold = ?, revenue = ?
                       WHERE id = ?""",
                    (new_rank, new_rating, new_plays, new_copies, new_revenue, existing['id'])
                )

                # Delete the source ranking
                cur.execute("DELETE FROM rankings WHERE id = ?", (src_ranking['id'],))
            else:
                # No conflict, just move the ranking to target
                print(f"    {source_id}: moving rank #{src_ranking['rank']} to target")
                cur.execute(
                    "UPDATE rankings SET game_id = ? WHERE id = ?",
                    (target_game['id'], src_ranking['id'])
                )

        # Delete the source game (now has no rankings)
        cur.execute("DELETE FROM games WHERE id = ?", (source_game['id'],))


def rename_games(cur, renames: dict[str, str]):
    """Rename games (change display title)."""
    for normalized, new_title in renames.items():
        cur.execute(
            "SELECT id, title FROM games WHERE normalized_title = ?",
            (normalized,)
        )
        game = cur.fetchone()
        if not game:
            print(f"  [RENAME] Not found: {normalized}")
            continue

        if game['title'] != new_title:
            print(f"  [RENAME] '{game['title']}' -> '{new_title}'")
            cur.execute(
                "UPDATE games SET title = ? WHERE id = ?",
                (new_title, game['id'])
            )


def strip_trademark_symbols(cur):
    """Remove ™, ®, © symbols from all game titles."""
    cur.execute("SELECT id, title FROM games WHERE title LIKE '%™%' OR title LIKE '%®%' OR title LIKE '%©%'")
    games = cur.fetchall()

    for game in games:
        old_title = game['title']
        new_title = old_title.replace('™', '').replace('®', '').replace('©', '')
        # Clean up any double spaces left behind
        while '  ' in new_title:
            new_title = new_title.replace('  ', ' ')
        new_title = new_title.strip()

        if old_title != new_title:
            print(f"  [STRIP] '{old_title}' -> '{new_title}'")
            cur.execute("UPDATE games SET title = ? WHERE id = ?", (new_title, game['id']))


def merge_duplicates():
    """Process all merges, deletes, and renames from aliases.json."""
    config = load_config()

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    # Order matters: delete first, then merge, then rename
    if config.get("deletes"):
        print("Deleting games...")
        delete_games(cur, config["deletes"])
        conn.commit()

    if config.get("merges"):
        print("\nMerging games...")
        merge_games(cur, config["merges"])
        conn.commit()

    if config.get("renames"):
        print("\nRenaming games...")
        rename_games(cur, config["renames"])
        conn.commit()

    print("\nStripping trademark symbols...")
    strip_trademark_symbols(cur)
    conn.commit()

    conn.close()
    print("\nDone!")


if __name__ == "__main__":
    print("Processing aliases.json...\n")
    merge_duplicates()
