"""Wikipedia scraper - scrapes best-selling video games list."""

import re
import time

from . import BaseScraper, ScrapedGame


class WikipediaBestSellingScraper(BaseScraper):
    """Scrapes Wikipedia's list of best-selling video games."""

    SOURCE_ID = "wikipedia_bestselling"
    SOURCE_NAME = "Wikipedia (Best Selling)"
    SOURCE_COLOR = "#54595D"

    BASE_URL = "https://en.wikipedia.org/wiki/List_of_best-selling_video_games"
    MAX_GAMES = 200

    def scrape(self) -> list[ScrapedGame]:
        print(f"Scraping {self.SOURCE_NAME}...")

        try:
            self.page.goto(self.BASE_URL, wait_until="domcontentloaded", timeout=60000)
            time.sleep(3)

            games = []

            # Find the main sortable table
            table = self.page.query_selector('table.wikitable.sortable')
            if not table:
                print("  Could not find best-selling games table")
                return []

            rows = table.query_selector_all('tbody tr')

            for row in rows:
                if len(games) >= self.MAX_GAMES:
                    break

                try:
                    # Title is in th (row header), rank and sales in td
                    title_cell = row.query_selector('th')
                    cells = row.query_selector_all('td')

                    if not title_cell or len(cells) < 2:
                        continue

                    # Rank is in first td
                    rank_text = cells[0].inner_text().strip()
                    try:
                        rank = int(rank_text)
                    except ValueError:
                        continue

                    # Title is in th (may have links)
                    title_link = title_cell.query_selector('a')
                    if title_link:
                        title = title_link.inner_text().strip()
                    else:
                        title = title_cell.inner_text().strip()

                    # Clean up title (remove footnote markers like [a])
                    title = re.sub(r'\[.*?\]', '', title).strip()

                    if not title:
                        continue

                    # Sales in millions is in second td
                    sales_text = cells[1].inner_text().strip()
                    # Parse sales (e.g., "350", "82.9")
                    sales_match = re.search(r'([\d.]+)', sales_text)
                    copies_sold = None
                    if sales_match:
                        try:
                            # Convert millions to actual number
                            copies_sold = int(float(sales_match.group(1)) * 1_000_000)
                        except ValueError:
                            pass

                    games.append(ScrapedGame(
                        title=title,
                        rank=rank,
                        copies_sold=copies_sold,
                    ))

                except Exception:
                    continue

            print(f"  Found {len(games)} games")
            return games

        except Exception as e:
            print(f"  Error: {e}")
            import traceback
            traceback.print_exc()
            return []
