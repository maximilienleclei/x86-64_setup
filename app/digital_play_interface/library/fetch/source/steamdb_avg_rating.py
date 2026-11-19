"""Scrape SteamDB top-rated games (filtered by minimum reviews)."""

import json
import re
import time
from pathlib import Path

URL = "https://steamdb.info/stats/gameratings/"
MIN_REVIEWS = 10000
MAX_GAMES = 200
ROWS_PER_PAGE = 100

OUTPUT_FILE = Path(__file__).with_suffix(".json")


def parse_count(text: str) -> int:
    """Parse number with commas."""
    return int(text.replace(',', '').strip()) if text else 0


def scrape(page) -> list[dict]:
    """Scrape top-rated games from SteamDB.

    Returns list of {"title": str, "rank": int}
    """
    print("Loading SteamDB...")
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from utils import wait_for_cloudflare
    wait_for_cloudflare(page)
    time.sleep(5)

    all_rows = []
    seen = set()
    page_num = 0

    while len(all_rows) < MAX_GAMES:
        page_num += 1
        print(f"  Page {page_num}...")

        for tr in page.query_selector_all('table tbody tr'):
            try:
                cells = tr.query_selector_all('td')
                if len(cells) < 10:
                    continue

                name = cells[2].inner_text().strip()
                # Name cell is "<name>\n<type>" (Application, Demo, Soundtrack, Config...)
                kind = name.split('\n')[1].strip() if '\n' in name else ''
                if kind == 'Config':
                    continue  # not a game (e.g. "Friend's Pass")
                name = name.split('\n')[0].strip()

                if name in seen:
                    continue

                reviews_text = cells[8].inner_text().strip()
                reviews = parse_count(reviews_text)

                if reviews >= MIN_REVIEWS:
                    seen.add(name)
                    all_rows.append({"title": name, "reviews": reviews})
            except:
                continue

        print(f"    Got {len(all_rows)} games so far")

        if len(all_rows) >= MAX_GAMES:
            break

        next_btn = page.query_selector('button.dt-paging-button.next:not(.disabled)')
        if next_btn:
            next_btn.click()
            time.sleep(2)
        else:
            break

    # Assign ranks
    games = []
    for i, row in enumerate(all_rows[:MAX_GAMES]):
        games.append({"title": row["title"], "rank": i + 1})
        print(f"  [{i + 1}] {row['title']}")

    print(f"Final: {len(games)} games")
    return games


def save(games: list[dict]):
    """Save results using shared utility."""
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from utils import save_games
    save_games(games, OUTPUT_FILE)


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright

    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from utils import cloudflare_browser

    # Cloudflare blocks automated browsers: this opens a normal Chromium window
    # and waits for you to solve the challenge by hand if one appears.
    with sync_playwright() as p:
        with cloudflare_browser(p, "steamdb", URL) as page:
            games = scrape(page)
            save(games)
