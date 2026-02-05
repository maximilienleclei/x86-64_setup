"""Scrape SteamDB games sorted by review count."""

import json
import re
import time
from pathlib import Path

URL = "https://steamdb.info/stats/gameratings/"
MAX_GAMES = 200
ROWS_PER_PAGE = 100

OUTPUT_FILE = Path(__file__).with_suffix(".json")


def parse_count(text: str) -> int:
    return int(text.replace(',', '').strip()) if text else 0


def scrape(page) -> list[dict]:
    """Scrape games sorted by reviews from SteamDB."""
    print("Loading SteamDB...")
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(5)

    # Click Reviews column to sort
    header = page.query_selector('th:has-text("Reviews")')
    if header:
        header.click()
        time.sleep(2)

    all_rows = []
    seen = set()
    page_num = 0
    pages_needed = (MAX_GAMES + ROWS_PER_PAGE - 1) // ROWS_PER_PAGE

    while len(all_rows) < MAX_GAMES and page_num < pages_needed:
        page_num += 1
        print(f"  Page {page_num}...")

        for tr in page.query_selector_all('table tbody tr'):
            try:
                cells = tr.query_selector_all('td')
                if len(cells) < 10:
                    continue

                name = cells[2].inner_text().strip()
                name = re.sub(r'\n(Application|Demo|Soundtrack)$', '', name)

                if name in seen:
                    continue
                seen.add(name)

                all_rows.append({"title": name})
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
    from fetch_utils import save_games
    save_games(games, OUTPUT_FILE)


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.firefox.launch(headless=True)
        page = browser.new_page()
        games = scrape(page)
        save(games)
        browser.close()
