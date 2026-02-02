"""SteamDB scraper - scrapes game ratings, reviews, and peak players."""

import re
import time

from . import BaseScraper, ScrapedGame, parse_count


class SteamDBBaseScraper(BaseScraper):
    """Base class for SteamDB scrapers."""

    BASE_URL = "https://steamdb.info/stats/gameratings/"
    MAX_GAMES = 200
    ROWS_PER_PAGE = 100

    # Override in subclasses
    SORT_COLUMN = ""  # Column header text to click for sorting

    def _sort_by_column(self):
        """Click column header to sort descending."""
        if not self.SORT_COLUMN:
            return

        header = self.page.query_selector(f'th:has-text("{self.SORT_COLUMN}")')
        if header:
            header.click()
            time.sleep(2)

    def _go_to_next_page(self) -> bool:
        """Click next page button. Returns True if successful."""
        next_btn = self.page.query_selector('button.dt-paging-button.next:not(.disabled)')
        if next_btn:
            next_btn.click()
            time.sleep(2)
            return True
        return False

    def _parse_rows(self) -> list[dict]:
        """Parse current page rows."""
        rows = []
        for tr in self.page.query_selector_all('table tbody tr'):
            try:
                cells = tr.query_selector_all('td')
                if len(cells) < 10:
                    continue

                # Extract data from cells
                # Columns: #, icon, Name, %, Price, Rating, Release, Follows, Reviews, Peak
                rank_text = cells[0].inner_text().strip().rstrip('.')
                name = cells[2].inner_text().strip()
                # Clean up name (remove "Application", "Demo" suffixes)
                name = re.sub(r'\n(Application|Demo|Soundtrack)$', '', name)

                rating_text = cells[5].inner_text().strip()
                reviews_text = cells[8].inner_text().strip()
                peak_text = cells[9].inner_text().strip()

                # Parse values
                try:
                    rank = int(rank_text)
                except ValueError:
                    rank = len(rows) + 1

                # Rating is percentage like "97.74%"
                rating_match = re.search(r'([\d.]+)%?', rating_text)
                rating = float(rating_match.group(1)) if rating_match else None

                reviews = parse_count(reviews_text.replace(',', ''))
                peak = parse_count(peak_text.replace(',', ''))

                rows.append({
                    'rank': rank,
                    'title': name,
                    'rating': rating,
                    'reviews': reviews,
                    'peak': peak,
                })
            except Exception:
                continue
        return rows

    def scrape(self) -> list[ScrapedGame]:
        print(f"Scraping {self.SOURCE_NAME}...")

        # Create a fresh page to avoid Cloudflare blocking on consecutive requests
        context = self.page.context
        fresh_page = context.new_page()
        original_page = self.page
        self.page = fresh_page

        try:
            self.page.goto(self.BASE_URL, wait_until="domcontentloaded", timeout=60000)
            time.sleep(5)

            # Sort by desired column
            self._sort_by_column()

            all_rows = []
            page_num = 0
            pages_needed = (self.MAX_GAMES + self.ROWS_PER_PAGE - 1) // self.ROWS_PER_PAGE

            while len(all_rows) < self.MAX_GAMES and page_num < pages_needed:
                page_num += 1
                print(f"  [Page {page_num}/{pages_needed}] Fetching...")

                rows = self._parse_rows()
                all_rows.extend(rows)

                if len(all_rows) >= self.MAX_GAMES:
                    break

                if not self._go_to_next_page():
                    break

            # Process and return games
            games = self._process_rows(all_rows[:self.MAX_GAMES])
            print(f"  Found {len(games)} games")
            return games

        except Exception as e:
            print(f"  Error: {e}")
            import traceback
            traceback.print_exc()
            return []

        finally:
            # Clean up and restore original page
            fresh_page.close()
            self.page = original_page

    def _process_rows(self, rows: list[dict]) -> list[ScrapedGame]:
        """Process rows into ScrapedGame objects. Override in subclasses."""
        raise NotImplementedError


class SteamDBRatingScraper(SteamDBBaseScraper):
    """Scrapes SteamDB games sorted by rating, filtered by minimum reviews."""

    SOURCE_ID = "steamdb_rating"
    SOURCE_NAME = "SteamDB (Rating)"
    SOURCE_COLOR = "#1B2838"

    SORT_COLUMN = ""  # Default sort is already by rating
    MIN_REVIEWS = 10000

    def _process_rows(self, rows: list[dict]) -> list[ScrapedGame]:
        games = []
        filtered = 0
        for row in rows:
            if row['reviews'] < self.MIN_REVIEWS:
                filtered += 1
                continue

            # Convert rating from percentage (0-100) to 0-5 scale
            rating = row['rating'] / 20.0 if row['rating'] else None
            games.append(ScrapedGame(
                title=row['title'],
                rank=len(games) + 1,  # Re-rank after filtering
                rating=rating,
                plays=row['reviews'],  # Store review count in plays
            ))
        print(f"  Filtered {filtered} games with < {self.MIN_REVIEWS} reviews")
        return games


class SteamDBReviewsScraper(SteamDBBaseScraper):
    """Scrapes SteamDB games sorted by review count."""

    SOURCE_ID = "steamdb_reviews"
    SOURCE_NAME = "SteamDB (Reviews)"
    SOURCE_COLOR = "#2A475E"

    SORT_COLUMN = "Reviews"

    def _process_rows(self, rows: list[dict]) -> list[ScrapedGame]:
        games = []
        for i, row in enumerate(rows):
            rating = row['rating'] / 20.0 if row['rating'] else None
            games.append(ScrapedGame(
                title=row['title'],
                rank=i + 1,
                rating=rating,
                plays=row['reviews'],
            ))
        return games


class SteamDBPeakScraper(SteamDBBaseScraper):
    """Scrapes SteamDB games sorted by peak concurrent players."""

    SOURCE_ID = "steamdb_peak"
    SOURCE_NAME = "SteamDB (Peak Players)"
    SOURCE_COLOR = "#3D6D99"

    SORT_COLUMN = "Peak"

    def _process_rows(self, rows: list[dict]) -> list[ScrapedGame]:
        games = []
        for i, row in enumerate(rows):
            rating = row['rating'] / 20.0 if row['rating'] else None
            games.append(ScrapedGame(
                title=row['title'],
                rank=i + 1,
                rating=rating,
                plays=row['peak'],  # Store peak players in plays
            ))
        return games
