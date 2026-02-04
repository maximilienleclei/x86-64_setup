#!/usr/bin/env python3
"""Merge all ranking JSONs and apply aliases (deletes, merges, renames).

Reads all JSON files from a_fetch_collections/, normalizes titles, applies
aliases.json transformations, and outputs a single merged JSON.

Franchise data (wikipedia_franchise_sales) is handled specially: after merging
all games, each game is checked against franchise patterns. If a game's title
matches a franchise pattern, it gets that franchise's rank.

Output format:
{
    "normalized_title": {
        "display_title": "Game Name",
        "collections": {
            "source_id": {"curr_rank": 1, "prev_rank": 2},
            ...
        }
    }
}
"""

import json
import re
from pathlib import Path

# Paths
LIBRARY_DIR = Path(__file__).parent
INPUT_DIR = LIBRARY_DIR / "fetch"
MERGE_DIR = LIBRARY_DIR / "merge"
FIX_FILE = MERGE_DIR / "fix.json"
OUTPUT_FILE = MERGE_DIR / "merged_collections.json"
FRANCHISE_FILE = INPUT_DIR / "wikipedia_franchise_sales.json"
FRANCHISE_SOURCE_ID = "wikipedia_franchise_sales"
ADDITIONAL_FILE = MERGE_DIR / "additional_collections.json"


def normalize_title(title: str) -> str:
    """Normalize game title for matching across sources."""
    # Normalize apostrophe variants (handle curly quotes, smart quotes)
    title = title.replace("\u2019", "'")  # Right single quotation mark (U+2019)
    title = title.replace("\u2018", "'")  # Left single quotation mark (U+2018)
    title = title.replace("`", "'")  # Backtick
    title = title.replace("\u00b4", "'")  # Acute accent (U+00B4)
    title = title.lower().strip()

    # Remove edition suffixes
    title = re.sub(
        r"\s*[-:]\s*(definitive|complete|goty|game of the year|remastered|"
        r"enhanced|special|ultimate|deluxe|digital deluxe)\s*edition.*$",
        "",
        title,
        flags=re.I,
    )

    # Remove parenthetical content at end (e.g., "(2020)")
    title = re.sub(r"\s*\([^)]*\)\s*$", "", title)

    # Remove trademark symbols
    title = re.sub(r"[™®©]", "", title)

    # Convert Roman numerals to Arabic
    roman_map = {
        "II": "2", "III": "3", "IV": "4", "V": "5",
        "VI": "6", "VII": "7", "VIII": "8", "IX": "9",
        "X": "10", "XI": "11", "XII": "12", "XIII": "13",
        "XIV": "14", "XV": "15", "XVI": "16", "XVII": "17",
        "XVIII": "18", "XIX": "19", "XX": "20",
    }

    def roman_to_arabic(match: re.Match) -> str:
        return roman_map.get(match.group(1).upper(), match.group(1))

    title = re.sub(
        r"\b(XX|XIX|XVIII|XVII|XVI|XV|XIV|XIII|XII|XI|X|IX|VIII|VII|VI|V|IV|III|II)\b",
        roman_to_arabic,
        title,
        flags=re.IGNORECASE,
    )

    # Normalize whitespace
    title = re.sub(r"\s+", " ", title).strip()

    return title


def get_source_id(filename: str) -> str:
    """Extract source ID from filename (e.g., 'backloggd_avg_rating.json' -> 'backloggd_avg_rating')."""
    return Path(filename).stem


def main():
    # Load aliases
    with open(FIX_FILE, "r", encoding="utf-8") as f:
        aliases = json.load(f)

    deletes = set(normalize_title(t) for t in aliases.get("deletes", []))
    merges = {normalize_title(k): normalize_title(v) for k, v in aliases.get("merges", {}).items()}
    renames = {normalize_title(k): v for k, v in aliases.get("renames", {}).items()}

    # Merged data: normalized_title -> {display_title, collections}
    games: dict[str, dict] = {}

    # Process each source JSON
    json_files = sorted(INPUT_DIR.glob("*.json"))
    print(f"Processing {len(json_files)} source files...")

    for json_file in json_files:
        # Skip franchise file (different format)
        if "franchise" in json_file.name:
            continue

        source_id = get_source_id(json_file.name)
        print(f"  {source_id}...", end=" ")

        with open(json_file, "r", encoding="utf-8") as f:
            entries = json.load(f)

        added = 0
        skipped = 0
        merged_count = 0

        for entry in entries:
            original_title = entry["title"]
            normalized = normalize_title(original_title)

            # Skip if in deletes list
            if normalized in deletes:
                skipped += 1
                continue

            # Apply merges (redirect to canonical title)
            if normalized in merges:
                normalized = merges[normalized]
                merged_count += 1

            # Get or create game entry
            if normalized not in games:
                # Use rename if available, otherwise use original title
                display_title = renames.get(normalized, original_title)
                # Normalize apostrophes in display title too
                display_title = display_title.replace("\u2019", "'").replace("\u2018", "'")
                # Remove trademark symbols
                display_title = re.sub(r"[™®©]", "", display_title)
                games[normalized] = {
                    "display_title": display_title,
                    "collections": [],
                }

            # Add ranking for this source (or update if better rank)
            existing = None
            for i, c in enumerate(games[normalized]["collections"]):
                if isinstance(c, dict) and c.get("source") == source_id:
                    existing = (i, c)
                    break

            if existing:
                # Keep the better (lower) rank
                idx, old = existing
                if entry["curr_rank"] < old["curr_rank"]:
                    games[normalized]["collections"][idx] = {
                        "source": source_id,
                        "curr_rank": entry["curr_rank"],
                        "prev_rank": entry["prev_rank"],
                    }
            else:
                games[normalized]["collections"].append({
                    "source": source_id,
                    "curr_rank": entry["curr_rank"],
                    "prev_rank": entry["prev_rank"],
                })
            added += 1

        print(f"{added} added, {skipped} deleted, {merged_count} merged")

    # Load franchise data for mapping
    franchise_map = {}
    if FRANCHISE_FILE.exists():
        with open(FRANCHISE_FILE, "r", encoding="utf-8") as f:
            franchises = json.load(f)
            for franchise_info in franchises:
                franchise_map[franchise_info["franchise"]] = franchise_info["rank"]

    # Process additional games (collections as pseudo-sources with no ranks)
    if ADDITIONAL_FILE.exists():
        print(f"  additional_collections...", end=" ")
        with open(ADDITIONAL_FILE, "r", encoding="utf-8") as f:
            additional = json.load(f)

        added = 0
        for entry in additional:
            original_title = entry["title"]
            normalized = normalize_title(original_title)

            # Get or create game entry
            if normalized not in games:
                display_title = renames.get(normalized, original_title)
                display_title = display_title.replace("\u2019", "'").replace("\u2018", "'")
                # Remove trademark symbols
                display_title = re.sub(r"[™®©]", "", display_title)
                games[normalized] = {
                    "display_title": display_title,
                    "collections": [],
                }

            # Add each collection (franchise names mapped to rankings, others as strings)
            for collection in entry.get("collections", []):
                if collection in franchise_map:
                    # Map franchise name to its ranking (use wikipedia_franchise_sales as source)
                    games[normalized]["collections"].append({
                        "source": FRANCHISE_SOURCE_ID,
                        "curr_rank": franchise_map[collection],
                        "prev_rank": franchise_map[collection],
                    })
                else:
                    # Keep non-franchise collections as strings (coop, iconic, etc.)
                    games[normalized]["collections"].append(collection)
                added += 1

        print(f"{added} collection tags added")

    # Write output (sorted alphabetically)
    print(f"\nTotal games: {len(games)}")
    print(f"Writing to {OUTPUT_FILE}...")

    sorted_games = dict(sorted(games.items()))
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted_games, f, indent=2, ensure_ascii=False)

    print("Done!")


if __name__ == "__main__":
    main()
