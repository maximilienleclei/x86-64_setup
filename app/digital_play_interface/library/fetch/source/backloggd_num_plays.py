"""Scrape Backloggd most-played games."""

import json
import time
from pathlib import Path

URL = "https://backloggd.com/games/lib/popular/category:main_game/"
MAX_PAGES = 5
MAX_GAMES = 200

# Games sharing identical titles on Backloggd, listed in expected rank order.
# Years without parentheses so normalize_title produces distinct keys.
DUPLICATE_TITLES = {
    "God of War": ["God of War 2018", "God of War 2005"],
}

OUTPUT_FILE = Path(__file__).with_suffix(".json")


def scrape(page) -> list[dict]:
    """Scrape most-played games from Backloggd.

    Returns list of {"title": str, "rank": int}
    """
    print("Collecting games...")
    games = []
    seen = set()
    duplicate_counts = {}

    for page_num in range(1, MAX_PAGES + 1):
        url = f"{URL}?page={page_num}" if page_num > 1 else URL
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        time.sleep(2)

        for card in page.query_selector_all('div.card.game-cover'):
            if len(games) >= MAX_GAMES:
                break

            try:
                link = card.query_selector('a[href^="/games/"]')
                if not link:
                    continue

                href = link.get_attribute('href')
                if not href or '/games/lib/' in href or href == '/games/':
                    continue

                title_el = card.query_selector('div.game-text-centered')
                title = title_el.inner_text().strip() if title_el else None

                if not title or href in seen:
                    continue
                seen.add(href)

                if title in DUPLICATE_TITLES:
                    idx = duplicate_counts.get(title, 0)
                    variants = DUPLICATE_TITLES[title]
                    if idx < len(variants):
                        duplicate_counts[title] = idx + 1
                        title = variants[idx]

                if title:
                    games.append({"title": title, "rank": len(games) + 1})
                    print(f"  [{len(games)}] {title}")
            except:
                continue

        if len(games) >= MAX_GAMES:
            break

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

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()

        games = scrape(page)
        save(games)

        browser.close()
