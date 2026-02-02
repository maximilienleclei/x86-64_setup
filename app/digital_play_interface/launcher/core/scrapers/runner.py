#!/usr/bin/env python3
"""
Main scraping runner - orchestrates all scrapers and stores results in database.
"""

import json
from pathlib import Path

from playwright.sync_api import sync_playwright

from .database import (
    init_db,
    rotate_source,
    get_or_create_game,
    add_ranking,
    get_ranking_changes,
    get_sources_summary,
)
from .sources import normalize_title
from .sources.backloggd import BackloggdRatingScraper, BackloggdPopularityScraper
from .sources.gamalytic import GamalyticPopularityScraper, GamalyticRevenueScraper
from .sources.grouvee import GrouveeScraper
from .sources.hltb import HLTBCompletedScraper, HLTBReviewsScraper, HLTBRatingScraper
from .sources.steamdb import SteamDBRatingScraper, SteamDBReviewsScraper, SteamDBPeakScraper
from .sources.steam250 import Steam250Top250Scraper, Steam250ReviewsScraper
from .sources.wikipedia import WikipediaBestSellingScraper

# Data directory (relative to project root)
DATA_DIR = Path(__file__).parent.parent.parent.parent / "data"
CACHE_FILE = DATA_DIR / "scraper_cache.json"


def load_cache() -> dict:
    """Load the scraper cache from disk."""
    if CACHE_FILE.exists():
        with open(CACHE_FILE) as f:
            return json.load(f)
    return {}


def save_cache(cache: dict):
    """Save the scraper cache to disk."""
    with open(CACHE_FILE, "w") as f:
        json.dump(cache, f, indent=2)


# All available scrapers
SCRAPERS = [
    BackloggdRatingScraper,
    BackloggdPopularityScraper,
    GamalyticPopularityScraper,
    GamalyticRevenueScraper,
    GrouveeScraper,
    HLTBCompletedScraper,
    HLTBReviewsScraper,
    HLTBRatingScraper,
    SteamDBRatingScraper,
    SteamDBReviewsScraper,
    SteamDBPeakScraper,
    Steam250Top250Scraper,
    Steam250ReviewsScraper,
    WikipediaBestSellingScraper,
    # Add more scrapers here as they're implemented
]


def run_scrape(scraper_ids: list[str] | None = None):
    """
    Run scrapers and store results in database.

    Args:
        scraper_ids: List of SOURCE_IDs to run, or None for all
    """
    # Initialize
    conn = init_db()
    cache = load_cache()
    scraped_sources = []

    print("=" * 60)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            viewport={"width": 1920, "height": 1080},
            permissions=["clipboard-read", "clipboard-write"]
        )
        page = context.new_page()

        for scraper_class in SCRAPERS:
            # Skip if not in requested list
            if scraper_ids and scraper_class.SOURCE_ID not in scraper_ids:
                continue

            source_id = scraper_class.SOURCE_ID
            print(f"\n[{source_id}]")

            try:
                scraper = scraper_class(page, cache)
                games = scraper.scrape()

                if games:
                    # Rotate this source's data (delete previous, move current to previous)
                    rotate_source(conn, source_id)

                    # Store new rankings
                    for game in games:
                        normalized = normalize_title(game.title)
                        game_id = get_or_create_game(conn, game.title, normalized)
                        add_ranking(
                            conn,
                            game_id=game_id,
                            source=source_id,
                            rank=game.rank,
                            rating=game.rating,
                            plays=game.plays,
                            copies_sold=game.copies_sold,
                            revenue=game.revenue
                        )

                    print(f"  Stored {len(games)} games")
                    scraped_sources.append(source_id)
                else:
                    print(f"  No games found")

            except Exception as e:
                print(f"  Error: {e}")
                import traceback
                traceback.print_exc()

            # Save cache after each scraper
            save_cache(cache)

        browser.close()

    # Show ranking changes for scraped sources
    if scraped_sources:
        print("\n" + "=" * 60)
        print("RANKING CHANGES")
        print("=" * 60)

        for source in scraped_sources:
            changes = get_ranking_changes(conn, source)
            if changes:
                shown = 0
                for change in changes[:10]:  # Top 10 per source
                    if change.direction == "new":
                        print(f"  NEW: {change.game_title} ({change.source}) at #{change.new_rank}")
                    elif change.direction == "removed":
                        print(f"  REMOVED: {change.game_title} ({change.source}) was #{change.old_rank}")
                    elif change.direction == "up":
                        print(f"  ↑ {change.game_title} ({change.source}): #{change.old_rank} → #{change.new_rank} (+{change.change_amount})")
                    elif change.direction == "down":
                        print(f"  ↓ {change.game_title} ({change.source}): #{change.old_rank} → #{change.new_rank} ({change.change_amount})")
                    shown += 1
                if len(changes) > shown:
                    print(f"  ... and {len(changes) - shown} more changes")
            else:
                print(f"  {source}: No previous data to compare (first run)")

    # Show database summary
    print("\n" + "=" * 60)
    print("DATABASE SUMMARY")
    print("=" * 60)
    for src in get_sources_summary(conn):
        print(f"  {src['source']}: {src['game_count']} games")

    conn.close()
    print("\nDone!")


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1:
        # Run specific scrapers
        run_scrape(sys.argv[1:])
    else:
        # Run all scrapers
        run_scrape()
