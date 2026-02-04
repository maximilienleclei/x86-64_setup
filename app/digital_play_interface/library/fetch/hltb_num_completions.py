"""Scrape HowLongToBeat most completed games."""

import json
import time
from pathlib import Path

URL = "https://howlongtobeat.com/stats"
TABLE_HEADER = "Most Completed"
MAX_GAMES = 50

OUTPUT_FILE = Path(__file__).with_suffix(".json")


def scrape(page) -> list[dict]:
    """Scrape most completed games from HLTB.

    Returns list of {"title": str, "rank": int}
    """
    print("Loading HLTB stats...")
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(5)

    # Find the table
    table = None
    for t in page.query_selector_all('table'):
        header = t.query_selector('thead td.left')
        if header and TABLE_HEADER in header.inner_text():
            table = t
            break

    if not table:
        print(f"  Table '{TABLE_HEADER}' not found")
        return []

    games = []
    seen = set()
    for tr in table.query_selector_all('tbody tr.spreadsheet'):
        if len(games) >= MAX_GAMES:
            break

        try:
            rank_el = tr.query_selector('td.center')
            title_el = tr.query_selector('td.left a.text_blue')

            if not title_el:
                continue

            rank = int(rank_el.inner_text().strip()) if rank_el else len(games) + 1
            title = title_el.inner_text().strip()

            if title in seen:
                continue
            seen.add(title)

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
        browser = p.firefox.launch(headless=True)
        page = browser.new_page()

        games = scrape(page)
        save(games)

        browser.close()
