"""Scrape HowLongToBeat best rated games (filtered by min completions)."""

import json
import re
import time
from pathlib import Path

URL = "https://howlongtobeat.com/stats"
TABLE_HEADER = "Best Rated"
MIN_COMPLETIONS = 300
MAX_GAMES = 50

OUTPUT_FILE = Path(__file__).with_suffix(".json")


def parse_count(text: str) -> int:
    """Parse '73K' or '1.2M' to integer."""
    text = text.strip().upper()
    multiplier = 1
    if text.endswith('K'):
        multiplier = 1000
        text = text[:-1]
    elif text.endswith('M'):
        multiplier = 1000000
        text = text[:-1]
    try:
        return int(float(text) * multiplier)
    except ValueError:
        return 0


def scrape(page) -> list[dict]:
    """Scrape best rated games from HLTB, filtered by completions.

    Returns list of {"title": str, "rank": int}
    """
    print("Loading HLTB stats...")
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(5)

    table = None
    for t in page.query_selector_all('table'):
        header = t.query_selector('thead td.left')
        if header and TABLE_HEADER in header.inner_text():
            table = t
            break

    if not table:
        print(f"  Table '{TABLE_HEADER}' not found")
        return []

    # Collect candidates with their game IDs
    candidates = []
    seen = set()
    for tr in table.query_selector_all('tbody tr.spreadsheet'):
        try:
            title_el = tr.query_selector('td.left a.text_blue')
            if not title_el:
                continue

            title = title_el.inner_text().strip()
            if title in seen:
                continue
            seen.add(title)

            href = title_el.get_attribute('href')
            game_id = href.split('/')[-1] if href else None

            candidates.append({"title": title, "game_id": game_id})
        except:
            continue

    print(f"  Found {len(candidates)} candidates, filtering by completions >= {MIN_COMPLETIONS}...")

    # Filter by completions
    games = []
    for cand in candidates:
        if len(games) >= MAX_GAMES:
            break

        game_id = cand["game_id"]
        if not game_id:
            continue

        completions = _get_completions(page, game_id)

        if completions >= MIN_COMPLETIONS:
            games.append({"title": cand["title"], "rank": len(games) + 1})
            print(f"  [{len(games)}] {cand['title']} ({completions} completions)")
        else:
            print(f"  SKIP: {cand['title']} ({completions} completions)")

    print(f"Final: {len(games)} games")
    return games


def _get_completions(page, game_id: str) -> int:
    """Fetch completion count for a game."""
    try:
        url = f"https://howlongtobeat.com/game/{game_id}"
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        time.sleep(1)

        page_text = page.inner_text('body')
        match = re.search(r'(\d+\.?\d*[KkMm]?)\s*Beat', page_text)
        if match:
            return parse_count(match.group(1))
        return 0
    except Exception as e:
        print(f"    Error fetching game {game_id}: {e}")
        return 0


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
