"""Scrape Steam Free-to-Play top sellers (filtered by minimum reviews)."""

import json
import re
import time
from pathlib import Path

URL = "https://store.steampowered.com/genre/Free%20to%20Play/?flavor=contenthub_popular"
MAX_GAMES = 100
MIN_REVIEWS = 10000

OUTPUT_FILE = Path(__file__).with_suffix(".json")


def parse_review_count(text: str) -> int:
    """Parse review count from text like '12,345' or '1.2M'."""
    text = text.strip().replace(",", "").upper()
    if "M" in text:
        return int(float(text.replace("M", "")) * 1_000_000)
    if "K" in text:
        return int(float(text.replace("K", "")) * 1_000)
    try:
        return int(text)
    except ValueError:
        return 0


def scrape(page) -> list[dict]:
    """Scrape F2P top sellers from Steam, filtering by review count."""
    print("Loading Steam F2P page...", flush=True)
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(5)  # Wait for JS to load

    games = []
    seen = set()

    # Keep clicking "Show more" until no more or we hit max
    while len(games) < MAX_GAMES:
        # Find all game widgets
        widgets = page.query_selector_all('[class*="StoreSaleWidget"]')

        for widget in widgets:
            title_el = widget.query_selector('[class*="StoreSaleWidgetTitle"]')
            if not title_el:
                continue

            title = title_el.inner_text().strip()
            if not title or title in seen:
                continue

            # Find review count from text like "(2,476,948 English Reviews)"
            reviews = 0
            widget_text = widget.inner_text()
            match = re.search(r'\(([\d,]+)\s*English Reviews\)', widget_text, re.IGNORECASE)
            if match:
                reviews = parse_review_count(match.group(1))

            seen.add(title)

            if reviews >= MIN_REVIEWS:
                games.append({"title": title, "rank": len(games) + 1})
                print(f"  [{len(games)}] {title} ({reviews:,} reviews)", flush=True)
                if len(games) >= MAX_GAMES:
                    break
            else:
                print(f"  SKIP: {title} ({reviews:,} reviews)", flush=True)

        # Try to click "Show more" button
        show_more = page.query_selector('button:has-text("Show more")')
        if not show_more:
            show_more = page.query_selector('[class*="ShowMore"]')

        if show_more and show_more.is_visible():
            print("  Clicking 'Show more'...", flush=True)
            show_more.click()
            time.sleep(2)
        else:
            print("  No more 'Show more' button found", flush=True)
            break

    print(f"Final: {len(games)} games (min {MIN_REVIEWS:,} reviews)", flush=True)
    return games


def save(games: list[dict]):
    """Save results using shared utility."""
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from fetch_utils import save_games
    save_games(games, OUTPUT_FILE, min_games=10)  # Smaller list


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.firefox.launch(headless=True)
        page = browser.new_page()
        games = scrape(page)
        if games:
            save(games)
        browser.close()
