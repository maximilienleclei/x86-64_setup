#!/usr/bin/env python3
"""Debug script to inspect page structure."""

from playwright.sync_api import sync_playwright
from pathlib import Path
import time

debug_dir = Path(__file__).parent / "debug_html"
debug_dir.mkdir(exist_ok=True)

sites = [
    ("steam250", "https://steam250.com/top250"),
    ("grouvee", "https://www.grouvee.com/games/top/"),
    ("wikipedia", "https://en.wikipedia.org/wiki/List_of_best-selling_video_games"),
]

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
    page = context.new_page()

    for name, url in sites:
        print(f"\nFetching {name}...")
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            time.sleep(3)

            # Save HTML
            html = page.content()
            with open(debug_dir / f"{name}.html", "w") as f:
                f.write(html)

            # Save screenshot
            page.screenshot(path=str(debug_dir / f"{name}.png"), full_page=False)

            print(f"  Saved {name}.html and {name}.png")

        except Exception as e:
            print(f"  Error: {e}")

    browser.close()

print(f"\nDebug files saved to: {debug_dir}")
