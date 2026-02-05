"""Scrape Backloggd top-rated games (filtered by minimum plays)."""

import json
import re
import time
from pathlib import Path

URL = "https://backloggd.com/games/lib/rating/category:main_game/"
MIN_PLAYS = 3000
MAX_PAGES = 5
MAX_GAMES = 200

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
    """Scrape top-rated games from Backloggd.

    Returns list of {"title": str, "rank": int}
    """
    print("Collecting game URLs...")
    candidates = _collect_game_urls(page)
    print(f"Found {len(candidates)} candidates, filtering by plays >= {MIN_PLAYS}...")

    games = _filter_by_plays(page, candidates)
    print(f"Final: {len(games)} games")
    return games


def _collect_game_urls(page) -> list[tuple[str, str]]:
    """Collect game titles and URLs from listing pages."""
    candidates = []
    seen = set()

    for page_num in range(1, MAX_PAGES + 1):
        url = f"{URL}?page={page_num}" if page_num > 1 else URL
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        time.sleep(2)

        for card in page.query_selector_all('div.card.game-cover'):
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
                    candidates.append((title, href))
            except:
                continue

    return candidates


def _filter_by_plays(page, candidates: list[tuple[str, str]]) -> list[dict]:
    """Filter games by minimum play count."""
    games = []

    for i, (title, game_url) in enumerate(candidates):
        plays = _fetch_plays(page, game_url)

        if plays >= MIN_PLAYS:
            games.append({"title": title, "rank": len(games) + 1})
            print(f"  [{len(games)}] {title} ({plays} plays)")

            if len(games) >= MAX_GAMES:
                break
        else:
            print(f"  SKIP: {title} ({plays} plays)")

    return games


def _fetch_plays(page, game_url: str) -> int:
    """Fetch play count for a game."""
    try:
        page.goto(f"https://backloggd.com{game_url}", wait_until="domcontentloaded", timeout=30000)
        time.sleep(1)

        text = page.inner_text('body')
        match = re.search(r'Plays[\s\n]+(\d+\.?\d*[KkMm]?)', text)
        if match:
            return parse_count(match.group(1))
        return 0
    except Exception as e:
        print(f"    Error fetching {game_url}: {e}")
        return 0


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
