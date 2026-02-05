"""Scrape Wikipedia best-selling video games."""

import json
import re
import time
from pathlib import Path

URL = "https://en.wikipedia.org/wiki/List_of_best-selling_video_games"
MAX_GAMES = 200

OUTPUT_FILE = Path(__file__).with_suffix(".json")


def scrape(page) -> list[dict]:
    """Scrape best-selling games from Wikipedia."""
    print("Loading Wikipedia...")
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(3)

    games = []
    seen = set()

    # Find the main wikitable
    table = page.query_selector('table.wikitable.sortable')
    if not table:
        print("  Table not found")
        return []

    # Get all rows
    rows = table.query_selector_all('tbody tr')

    for row in rows:
        if len(games) >= MAX_GAMES:
            break

        try:
            # Get the text content of the row
            row_text = row.inner_text().strip()
            if not row_text:
                continue

            # Look for the first link which should be the game title
            links = row.query_selector_all('a[title]')
            if not links:
                continue

            # Get the game title from the first link that has a title attribute
            for link in links:
                title = link.inner_text().strip()
                title = re.sub(r'\[.*?\]', '', title).strip()

                # Exclude header rows and numeric-only titles
                if title and title not in seen and len(title) > 1 and not title.isdigit():
                    seen.add(title)
                    games.append({"title": title, "rank": len(games) + 1})
                    print(f"  [{len(games)}] {title}")
                    break

        except:
            continue

    print(f"Final: {len(games)} games")
    return games


def save(games: list[dict]):
    """Save results using shared utility."""
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from fetch_utils import save_games
    save_games(games, OUTPUT_FILE, min_games=10)  # Wikipedia list is smaller


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.firefox.launch(headless=True)
        page = browser.new_page()
        games = scrape(page)
        save(games)
        browser.close()
