#!/usr/bin/env python3
"""Debug SteamDB and Gamalytic."""

from playwright.sync_api import sync_playwright
from pathlib import Path
import time

debug_dir = Path(__file__).parent / "debug_html"
debug_dir.mkdir(exist_ok=True)

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        viewport={"width": 1920, "height": 1080}
    )
    page = context.new_page()

    # SteamDB
    print("Fetching SteamDB...")
    try:
        page.goto("https://steamdb.info/stats/gameratings/", wait_until="domcontentloaded", timeout=60000)
        time.sleep(8)
        page.screenshot(path=str(debug_dir / "steamdb.png"), full_page=False)
        with open(debug_dir / "steamdb.html", "w") as f:
            f.write(page.content())
        print("  Saved steamdb.png and steamdb.html")
    except Exception as e:
        print(f"  Error: {e}")

    # Gamalytic
    print("Fetching Gamalytic...")
    try:
        url = "https://gamalytic.com/game-list?sort_model=%5B%7B%22field%22%3A%22copiesSold%22%2C%22sort%22%3A%22desc%22%7D%5D"
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        time.sleep(10)
        page.screenshot(path=str(debug_dir / "gamalytic.png"), full_page=False)
        with open(debug_dir / "gamalytic.html", "w") as f:
            f.write(page.content())
        print("  Saved gamalytic.png and gamalytic.html")
    except Exception as e:
        print(f"  Error: {e}")

    browser.close()

print("Done!")
