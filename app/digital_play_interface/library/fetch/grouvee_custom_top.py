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
    """Save results, merging with existing data."""
    existing = {}
    if OUTPUT_FILE.exists():
        with open(OUTPUT_FILE) as f:
            for game in json.load(f):
                existing[game["title"]] = game

    new_titles = {g["title"] for g in games}
    result = []

    for title, game in existing.items():
        if title not in new_titles:
            prev_rank = game.get("curr_rank", -1)
            result.append({"title": title, "curr_rank": -1, "prev_rank": prev_rank})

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
