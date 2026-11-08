#!/usr/bin/env python3
"""Merge all ranking JSONs and apply aliases (deletes, merges, renames).

Reads all JSON files from fetch/, normalizes titles, applies
fix.json transformations, and outputs a single merged JSON.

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

import csv
import json
import logging
import re
from pathlib import Path

log = logging.getLogger("library.merge.run")

# Paths
LIBRARY_DIR = Path(__file__).parent.parent
MERGE_DIR = Path(__file__).parent
INPUT_DIR = LIBRARY_DIR / "fetch" / "source"
FIX_FILE = MERGE_DIR / "fix.json"
OUTPUT_FILE = MERGE_DIR / "library.json"
ADDITIONAL_FILE = MERGE_DIR / "extra.json"
SELECTED_FILE = LIBRARY_DIR.parent / "games.tsv"
SELECTED_TAG = "Selected"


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

    # Convert parenthetical year at end to plain year (e.g., "(2020)" -> "2020")
    title = re.sub(r"\s*\((\d{4})\)\s*$", r" \1", title)
    # Remove other parenthetical content at end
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


def loose_key(normalized: str) -> str:
    """Punctuation-insensitive key, for matching hand-typed titles to scraped ones."""
    return re.sub(r"[^\w]|_", "", normalized.replace("&", "and"))


def add_selected(games: dict[str, dict], merges: dict[str, str]) -> None:
    """Tag every game from games.tsv (personal play list) as Selected, adding missing ones.

    games.tsv titles are the preferred names: matched games get them as "name"
    (shown in the UI). "display_title" stays untouched since it's the identity
    for save backups and Proton prefixes.

    fix.json merges are only followed when a single games.tsv title maps onto the
    target; if several do (e.g. Halo 3 / Halo: Reach -> Master Chief Collection),
    the target is a collection and each listed game gets its own entry.
    """
    if not SELECTED_FILE.exists():
        return
    log.info("  selected (games.tsv)...")

    with open(SELECTED_FILE, "r", encoding="utf-8-sig", newline="") as f:
        titles = [(row.get("Game") or "").strip() for row in csv.DictReader(f, delimiter="\t")]
    titles = [t for t in titles if t]

    by_loose = {}
    for normalized in games:
        by_loose.setdefault(loose_key(normalized), normalized)

    def lookup(normalized: str) -> str | None:
        if normalized in games:
            return normalized
        return by_loose.get(loose_key(normalized))

    # Merge targets claimed by several distinct listed games are collections
    claims: dict[str, set[str]] = {}
    for title in titles:
        normalized = normalize_title(title)
        if lookup(normalized) is None and normalized in merges:
            claims.setdefault(merges[normalized], set()).add(normalized)
    collections = {target for target, srcs in claims.items() if len(srcs) > 1}

    tagged = added = renamed = 0
    for title in titles:
        normalized = normalize_title(title)
        key = lookup(normalized)
        if key is None and merges.get(normalized) not in (None, *collections):
            key = lookup(merges[normalized])
        if key is None:
            games[normalized] = {"display_title": title, "collections": []}
            by_loose.setdefault(loose_key(normalized), normalized)
            key = normalized
            added += 1

        entry = games[key]
        if SELECTED_TAG in entry["collections"]:
            continue  # Listed twice (e.g. remake with the same name) - first name wins
        entry["collections"].append(SELECTED_TAG)
        tagged += 1
        if entry["display_title"] != title:
            entry["name"] = title
            renamed += 1

    log.info(f"{tagged} tagged ({added} new games, {renamed} renamed)")


def rank_key(rank: int) -> float:
    """Sort key for ranks: lower is better, and -1 (dropped off the list) is the worst."""
    return rank if rank > 0 else float("inf")


def get_source_id(filename: str) -> str:
    """Extract source ID from filename (e.g., 'backloggd_avg_rating.json' -> 'backloggd_avg_rating')."""
    return Path(filename).stem


def main() -> None:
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
    log.info(f"Processing {len(json_files)} source files...")

    for json_file in json_files:
        source_id = get_source_id(json_file.name)
        log.info(f"  {source_id}...")

        try:
            with open(json_file, "r", encoding="utf-8") as f:
                entries = json.load(f)
        except json.JSONDecodeError as e:
            log.warning(f"Skipping {json_file.name}: invalid JSON: {e}")
            log.info("skipped (bad JSON)")
            continue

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
                # Keep the better (lower) rank; -1 (fell off the list) never beats a real rank
                idx, old = existing
                if rank_key(entry["curr_rank"]) < rank_key(old["curr_rank"]):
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

        log.info(f"{added} added, {skipped} deleted, {merged_count} merged")

    # Process additional games (collections as string tags, no ranks)
    if ADDITIONAL_FILE.exists():
        log.info(f"  additional_collections...")
        try:
            with open(ADDITIONAL_FILE, "r", encoding="utf-8") as f:
                additional = json.load(f)
        except json.JSONDecodeError as e:
            log.warning(f"Skipping extra.json: invalid JSON: {e}")
            log.info("skipped (bad JSON)")
            additional = {}

        added = 0
        for collection, titles in additional.items():
            for original_title in titles:
                normalized = normalize_title(original_title)

                # Get or create game entry
                if normalized not in games:
                    display_title = renames.get(normalized, original_title)
                    display_title = display_title.replace("\u2019", "'").replace("\u2018", "'")
                    display_title = re.sub(r"[™®©]", "", display_title)
                    games[normalized] = {
                        "display_title": display_title,
                        "collections": [],
                    }

                games[normalized]["collections"].append(collection)
                added += 1

        log.info(f"{added} collection tags added")

    add_selected(games, merges)

    # Write output (sorted alphabetically)
    log.info(f"\nTotal games: {len(games)}")
    log.info(f"Writing to {OUTPUT_FILE}...")

    sorted_games = dict(sorted(games.items()))
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted_games, f, indent=2, ensure_ascii=False)

    log.info("Done!")


if __name__ == "__main__":
    main()
