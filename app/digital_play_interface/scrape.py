#!/usr/bin/env python3
"""
Main scraping runner - orchestrates all scrapers and stores results in database.
"""

import json
from pathlib import Path

from playwright.sync_api import sync_playwright

from database import (
    init_db,
    start_scrape_run,
    finalize_scrape_run,
    get_or_create_game,
    add_ranking,
    get_ranking_changes,
)
from scrapers import normalize_title
from scrapers.backloggd import BackloggdRatingScraper, BackloggdPopularityScraper
from scrapers.gamalytic import GamalyticPopularityScraper, GamalyticRevenueScraper

# Cache file for scraper data (plays counts, etc.)
CACHE_FILE = Path(__file__).parent / "scraper_cache.json"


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
    run_id = start_scrape_run(conn)

    print(f"Started scrape run #{run_id}")
    print("=" * 60)

    success = True
    scraped_any = False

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

            print(f"\n[{scraper_class.SOURCE_ID}]")

            try:
                scraper = scraper_class(page, cache)
                games = scraper.scrape()

                # Store in database
                for game in games:
                    normalized = normalize_title(game.title)
                    game_id = get_or_create_game(conn, game.title, normalized)
                    add_ranking(
                        conn,
                        game_id=game_id,
                        source=scraper_class.SOURCE_ID,
                        rank=game.rank,
                        scrape_run_id=run_id,
                        rating=game.rating,
                        plays=game.plays,
                        copies_sold=game.copies_sold,
                        revenue=game.revenue
                    )

                print(f"  Stored {len(games)} games in database")
                scraped_any = True

            except Exception as e:
                print(f"  Error: {e}")
                success = False

            # Save cache after each scraper
            save_cache(cache)

        browser.close()

    # Only finalize if we successfully scraped something
    if scraped_any and success:
        finalize_scrape_run(conn, run_id)
        print("\nScrape finalized - rotated current/previous.")
    elif scraped_any:
        print("\nScrape had errors - not replacing previous data.")
    else:
        print("\nNo data scraped.")

    # Show ranking changes
    print("\n" + "=" * 60)
    print("RANKING CHANGES")
    print("=" * 60)

    changes = get_ranking_changes(conn)
    if not changes:
        print("No previous data to compare (first run)")
    else:
        for change in changes[:20]:  # Top 20 changes
            if change.direction == "new":
                print(f"  NEW: {change.game_title} ({change.source}) at #{change.new_rank}")
            elif change.direction == "removed":
                print(f"  REMOVED: {change.game_title} ({change.source}) was #{change.old_rank}")
            elif change.direction == "up":
                print(f"  ↑ {change.game_title} ({change.source}): #{change.old_rank} → #{change.new_rank} (+{change.change_amount})")
            elif change.direction == "down":
                print(f"  ↓ {change.game_title} ({change.source}): #{change.old_rank} → #{change.new_rank} ({change.change_amount})")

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
