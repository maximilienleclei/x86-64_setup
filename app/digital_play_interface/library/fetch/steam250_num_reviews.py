"""Scrape Steam250 most reviewed games."""

import json
import time
from pathlib import Path

URL = "https://steam250.com/reviews"
MAX_GAMES = 200
SKIP_TITLES = {"Steam Top 250", "Club 250", "Steam 250", "Rankings", "Tags", "Deals", "Dates", "Most Reviewed 250", "Top 250"}

OUTPUT_FILE = Path(__file__).with_suffix(".json")


def scrape(page) -> list[dict]:
    """Scrape most reviewed from Steam250."""
    print("Loading Steam250...")
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(3)

    games = []
    seen = set()

    for el in page.query_selector_all('[data-title]'):
        if len(games) >= MAX_GAMES:
            break

        title = el.get_attribute('data-title')
        if not title or title in seen or title in SKIP_TITLES:
            continue

        seen.add(title)
        games.append({"title": title, "rank": len(games) + 1})
        print(f"  [{len(games)}] {title}")

    print(f"Final: {len(games)} games")
    return games


def save(games: list[dict]):
    existing = {}
    if OUTPUT_FILE.exists():
        with open(OUTPUT_FILE) as f:
            for game in json.load(f):
                existing[game["title"]] = game

    new_titles = {g["title"] for g in games}
    result = []

    for title, game in existing.items():
        if title not in new_titles:
            result.append({"title": title, "curr_rank": -1, "prev_rank": game.get("curr_rank", -1)})

    for game in games:
        title = game["title"]
        prev_rank = existing.get(title, {}).get("curr_rank", game["rank"])
        result.append({"title": title, "curr_rank": game["rank"], "prev_rank": prev_rank})

    with open(OUTPUT_FILE, "w") as f:
        json.dump(result, f, indent=2)

    print(f"Saved {len(result)} games to {OUTPUT_FILE}")


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.firefox.launch(headless=True)
        page = browser.new_page()
        games = scrape(page)
        save(games)
        browser.close()
