"""Scrape Backloggd most-played games."""

import json
import time
from pathlib import Path

URL = "https://backloggd.com/games/lib/popular/category:main_game/"
MAX_PAGES = 5
MAX_GAMES = 200

OUTPUT_FILE = Path(__file__).with_suffix(".json")


def scrape(page) -> list[dict]:
    """Scrape most-played games from Backloggd.

    Returns list of {"title": str, "rank": int}
    """
    print("Collecting games...")
    games = []
    seen = set()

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

                if title and title not in seen:
                    seen.add(title)
                    games.append({"title": title, "rank": len(games) + 1})
                    print(f"  [{len(games)}] {title}")
            except:
                continue

        if len(games) >= MAX_GAMES:
            break

    print(f"Final: {len(games)} games")
    return games


def save(games: list[dict]):
    """Save results, merging with existing data."""
    existing = {}
    if OUTPUT_FILE.exists():
        with open(OUTPUT_FILE) as f:
            for game in json.load(f):
                existing[game["title"]] = game

    new_titles = {g["title"] for g in games}
    result = []

    # Games that fell off
    for title, game in existing.items():
        if title not in new_titles:
            prev_rank = game.get("curr_rank", -1)
            result.append({"title": title, "curr_rank": -1, "prev_rank": prev_rank})

    # Current games
    for game in games:
        title = game["title"]
        curr_rank = game["rank"]
        prev_rank = existing.get(title, {}).get("curr_rank", curr_rank)
        result.append({"title": title, "curr_rank": curr_rank, "prev_rank": prev_rank})

    with open(OUTPUT_FILE, "w") as f:
        json.dump(result, f, indent=2)

    print(f"Saved {len(result)} games to {OUTPUT_FILE}")


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()

        games = scrape(page)
        save(games)

        browser.close()
