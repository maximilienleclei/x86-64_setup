"""Gamalytic scraper - scrapes game copies sold and revenue data via CSV export."""

import csv
import io
import time

from . import BaseScraper, ScrapedGame


class GamalyticPopularityScraper(BaseScraper):
    """Scrapes Gamalytic games sorted by copies sold."""

    SOURCE_ID = "gamalytic_popularity"
    SOURCE_NAME = "Gamalytic (Popularity)"
    SOURCE_COLOR = "#795548"

    BASE_URL = "https://gamalytic.com/game-list?sort_model=%5B%7B%22field%22%3A%22copiesSold%22%2C%22sort%22%3A%22desc%22%7D%5D"
    MAX_GAMES = 200

    def scrape(self) -> list[ScrapedGame]:
        print(f"Scraping {self.SOURCE_NAME}...")

        try:
            self.page.goto(self.BASE_URL, wait_until="domcontentloaded", timeout=60000)
            time.sleep(5)

            all_rows = []
            header = None
            page_num = 0

            while len(all_rows) < self.MAX_GAMES:
                page_num += 1
                print(f"  Fetching page {page_num}...")

                # Open menu and copy CSV to clipboard
                menu_btn = self.page.query_selector('[aria-haspopup="menu"], [aria-haspopup="true"]')
                if not menu_btn:
                    print("    Menu button not found")
                    break

                menu_btn.click()
                time.sleep(0.5)

                copy_item = self.page.query_selector('text=Copy CSV to clipboard')
                if not copy_item:
                    print("    Copy CSV option not found")
                    break

                copy_item.click()
                time.sleep(1)

                # Get clipboard content
                clipboard = self.page.evaluate('navigator.clipboard.readText()')

                # Parse CSV
                reader = csv.DictReader(io.StringIO(clipboard))
                rows = list(reader)

                if header is None and rows:
                    header = list(rows[0].keys())

                # Add rows
                for row in rows:
                    if len(all_rows) < self.MAX_GAMES:
                        all_rows.append(row)

                print(f"    Got {len(rows)} games, total: {len(all_rows)}")

                if len(all_rows) >= self.MAX_GAMES:
                    print(f"  Reached max {self.MAX_GAMES} games, stopping.")
                    break

                # Go to next page
                next_btn = self.page.query_selector('button[aria-label="Go to next page"]:not([disabled])')
                if next_btn:
                    next_btn.click()
                    time.sleep(2)
                else:
                    print("  No more pages.")
                    break

            # Convert to ScrapedGame objects
            games = []
            for i, row in enumerate(all_rows):
                title = row.get('name', '').strip()
                if not title:
                    continue

                try:
                    copies_sold = int(row.get('copiesSold', 0) or 0)
                except (ValueError, TypeError):
                    copies_sold = None

                try:
                    revenue = int(row.get('revenue', 0) or 0)
                except (ValueError, TypeError):
                    revenue = None

                games.append(ScrapedGame(
                    title=title,
                    rank=i + 1,
                    copies_sold=copies_sold,
                    revenue=revenue,
                ))

            print(f"  Found {len(games)} games")
            return games

        except Exception as e:
            print(f"  Error: {e}")
            import traceback
            traceback.print_exc()
            return []


class GamalyticRevenueScraper(GamalyticPopularityScraper):
    """Scrapes Gamalytic games sorted by revenue."""

    SOURCE_ID = "gamalytic_revenue"
    SOURCE_NAME = "Gamalytic (Revenue)"
    SOURCE_COLOR = "#607D8B"

    BASE_URL = "https://gamalytic.com/game-list?sort_model=%5B%7B%22field%22%3A%22revenue%22%2C%22sort%22%3A%22desc%22%7D%5D"
