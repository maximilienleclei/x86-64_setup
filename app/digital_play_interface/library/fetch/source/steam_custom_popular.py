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


APP_ID_RE = re.compile(r"/app/(\d+)")
GRID_JS = """() => [...document.querySelectorAll('[class*="ImpressionTrackedElement"] a[href*="/app/"]')]
    .map(a => a.getAttribute('href'))"""


SEARCH_URL = "https://store.steampowered.com/search/results/"
SEARCH_PAGE_SIZE = 100
SEARCH_MAX_PAGES = 30  # top 3000 F2P games by sales is plenty for >=10k reviews
SEARCH_ROW_RE = re.compile(
    r'data-ds-appid="(\d+)".*?<span class="title">(.*?)</span>(.*?)(?=data-ds-appid=|$)', re.DOTALL
)
SEARCH_REVIEWS_RE = re.compile(r"of the ([\d,]+) user reviews")


def fetch_review_index() -> dict[str, tuple[str, int]]:
    """Map app id -> (title, English review count) for popular Free to Play games.

    Steam removed the old /appreviews endpoint and the content hub page only
    shows review counts for a handful of games, so use the store search
    (tag 113 = Free to Play, language forced to English) instead.
    """
    import html
    import requests

    index: dict[str, tuple[str, int]] = {}
    for page_no in range(SEARCH_MAX_PAGES):
        try:
            r = requests.get(
                SEARCH_URL,
                params={
                    "query": "", "start": page_no * SEARCH_PAGE_SIZE, "count": SEARCH_PAGE_SIZE,
                    "tags": 113, "filter": "globaltopsellers", "infinite": 1, "cc": "us", "l": "english",
                },
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=30,
            )
            results = r.json().get("results_html", "")
        except (requests.RequestException, ValueError):
            break
        rows = SEARCH_ROW_RE.findall(results)
        if not rows:
            break
        for app_id, title, rest in rows:
            m = SEARCH_REVIEWS_RE.search(html.unescape(rest))
            reviews = int(m.group(1).replace(",", "")) if m else 0
            index[app_id] = (html.unescape(title).strip(), reviews)
        time.sleep(0.5)
    print(f"Indexed {len(index)} Free to Play games from store search", flush=True)
    return index


def fetch_app_fallback(app_id: str) -> tuple[str | None, int]:
    """Title + all-language review total for apps missing from the search index.

    The search omits some huge games (e.g. Counter-Strike 2, PUBG). The total
    includes non-English reviews, but those games clear the threshold anyway.
    """
    import requests

    try:
        r = requests.get(
            "https://store.steampowered.com/api/appdetails",
            params={"appids": app_id, "filters": "basic,recommendations", "l": "english", "cc": "us"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=20,
        )
        entry = r.json().get(app_id, {})
        if not entry.get("success"):
            return None, 0
        data = entry["data"]
        return data.get("name"), int(data.get("recommendations", {}).get("total", 0))
    except (requests.RequestException, ValueError, KeyError):
        return None, 0


def scrape(page) -> list[dict]:
    """Scrape F2P popular games from Steam in page order, filtering by English review count.

    The page only lists app links (review counts are missing for most games), so
    the order comes from the DOM and titles/reviews come from the store search.
    """
    print("Loading Steam F2P page...", flush=True)
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(5)  # Wait for JS to load

    review_index = fetch_review_index()
    games = []
    seen = set()

    while len(games) < MAX_GAMES:
        # App IDs in on-page order (deduplicated)
        for href in page.evaluate(GRID_JS):
            m = APP_ID_RE.search(href)
            if not m or m.group(1) in seen:
                continue
            app_id = m.group(1)
            seen.add(app_id)

            if app_id in review_index:
                title, reviews = review_index[app_id]
            else:
                title, reviews = fetch_app_fallback(app_id)
                time.sleep(0.3)
                if not title:
                    print(f"  SKIP: app {app_id} (no store data)", flush=True)
                    continue

            if reviews >= MIN_REVIEWS:
                games.append({"title": title, "rank": len(games) + 1})
                print(f"  [{len(games)}] {title} ({reviews:,} reviews)", flush=True)
                if len(games) >= MAX_GAMES:
                    break
            else:
                print(f"  SKIP: {title} ({reviews:,} reviews)", flush=True)

        if len(games) >= MAX_GAMES:
            break

        # Try to click "Show more" button
        show_more = page.query_selector('button:has-text("Show more")')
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
    from utils import save_games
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
