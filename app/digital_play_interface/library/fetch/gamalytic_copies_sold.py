"""Scrape Gamalytic games by copies sold (via CSV clipboard export)."""

import csv
import io
import json
import time
from pathlib import Path

URL = "https://gamalytic.com/game-list?sort_model=%5B%7B%22field%22%3A%22copiesSold%22%2C%22sort%22%3A%22desc%22%7D%5D"
MAX_GAMES = 200

OUTPUT_FILE = Path(__file__).with_suffix(".json")


def scrape(page) -> list[dict]:
    """Scrape games sorted by copies sold from Gamalytic.

    Returns list of {"title": str, "rank": int}
    """
    print("Loading Gamalytic...")
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(5)

    all_rows = []
    seen_titles = set()
    page_num = 0

    while len(all_rows) < MAX_GAMES:
        page_num += 1
        print(f"  Page {page_num}...")

        # Open menu and copy CSV
        menu_btn = page.query_selector('[aria-haspopup="menu"], [aria-haspopup="true"]')
        if not menu_btn:
            print("    Menu button not found")
            break

        menu_btn.click()
        time.sleep(0.5)

        copy_item = page.query_selector('text=Copy CSV to clipboard')
        if not copy_item:
            print("    Copy CSV option not found")
            break

        copy_item.click()
        time.sleep(1)

        # Read clipboard
        clipboard = page.evaluate('navigator.clipboard.readText()')
        reader = csv.DictReader(io.StringIO(clipboard))
        rows = list(reader)

        new_count = 0
        for row in rows:
            title = row.get('name', '').strip()
            if title and title not in seen_titles and len(all_rows) < MAX_GAMES:
                seen_titles.add(title)
                all_rows.append(row)
                new_count += 1

        print(f"    Got {new_count} new rows, total: {len(all_rows)}")

        if len(all_rows) >= MAX_GAMES:
            break

        # Next page
        next_btn = page.query_selector('button[aria-label="Go to next page"]:not([disabled])')
        if next_btn:
            next_btn.click()
            time.sleep(2)
        else:
            print("  No more pages")
            break

    # Convert to games
    games = []
    for i, row in enumerate(all_rows):
        title = row.get('name', '').strip()
        if title:
            games.append({"title": title, "rank": i + 1})
            print(f"  [{i + 1}] {title}")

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
        context = browser.new_context(
            permissions=["clipboard-read", "clipboard-write"]
        )
        page = context.new_page()

        games = scrape(page)
        save(games)

        browser.close()
