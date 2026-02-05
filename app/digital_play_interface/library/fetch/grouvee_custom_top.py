"""Scrape Grouvee top games list."""

import json
import time
from pathlib import Path

URL = "https://www.grouvee.com/games/top/"
MAX_GAMES = 200

OUTPUT_FILE = Path(__file__).with_suffix(".json")


def scrape(page) -> list[dict]:
    """Scrape top games from Grouvee.

    Returns list of {"title": str, "rank": int}
    """
    print("Loading Grouvee...")
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(3)

    # Scroll to load all games
    print("  Scrolling to load games...")
    for _ in range(10):
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        time.sleep(0.5)

    games = []
    seen = set()

    for container in page.query_selector_all('div.mb-3.border-bottom'):
        if len(games) >= MAX_GAMES:
            break

        try:
            title_el = container.query_selector('a.title-link')
            rank_el = container.query_selector('span.order-badge')

            if not title_el:
                continue

            title = title_el.inner_text().strip()
            if not title or title in seen:
                continue

            seen.add(title)
            rank = len(games) + 1
            if rank_el:
                rank_text = rank_el.inner_text().strip()
                if rank_text.isdigit():
                    rank = int(rank_text)

            games.append({"title": title, "rank": rank})
            print(f"  [{rank}] {title}")
        except:
            continue

    print(f"Final: {len(games)} games")
    return games


def save(games: list[dict]):
    """Save results using shared utility."""
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from fetch_utils import save_games
    save_games(games, OUTPUT_FILE)


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()

        games = scrape(page)
        save(games)

        browser.close()
