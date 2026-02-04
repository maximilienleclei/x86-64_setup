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
    table = page.query_selector('table.wikitable.sortable')
    if not table:
        print("  Table not found")
        return []

    for row in table.query_selector_all('tbody tr'):
        if len(games) >= MAX_GAMES:
            break

        try:
            title_cell = row.query_selector('th')
            cells = row.query_selector_all('td')

            if not title_cell or len(cells) < 2:
                continue

            rank_text = cells[0].inner_text().strip()
            try:
                rank = int(rank_text)
            except ValueError:
                continue

            title_link = title_cell.query_selector('a')
            title = title_link.inner_text().strip() if title_link else title_cell.inner_text().strip()
            title = re.sub(r'\[.*?\]', '', title).strip()

            if title and title not in seen:
                seen.add(title)
                games.append({"title": title, "rank": rank})
                print(f"  [{rank}] {title}")
        except:
            continue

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
        curr_rank = game["rank"]
        prev_rank = existing.get(title, {}).get("curr_rank", curr_rank)
        result.append({"title": title, "curr_rank": curr_rank, "prev_rank": prev_rank})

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
