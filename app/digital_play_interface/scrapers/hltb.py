"""HowLongToBeat scraper - scrapes game stats from HLTB."""

import re
import time

from . import BaseScraper, ScrapedGame, parse_count


class HLTBBaseScraper(BaseScraper):
    """Base class for HLTB scrapers."""

    BASE_URL = "https://howlongtobeat.com/stats"
    MAX_GAMES = 200

    # Override in subclasses
    TABLE_HEADER = ""  # e.g., "Most Completed", "Most Reviews", "Best Rated"
    VALUE_COLUMN = ""  # e.g., "Beat", "Reviews", "Score"

    def _find_table(self):
        """Find the table with the matching header."""
        tables = self.page.query_selector_all('table')
        for table in tables:
            header = table.query_selector('thead td.left')
            if header and self.TABLE_HEADER in header.inner_text():
                return table
        return None

    def _parse_table_rows(self, table) -> list[dict]:
        """Parse rows from a table."""
        rows = []
        for tr in table.query_selector_all('tbody tr.spreadsheet'):
            try:
                rank_el = tr.query_selector('td.center')
                title_el = tr.query_selector('td.left a.text_blue')
                value_el = tr.query_selector('td.right')

                if not title_el:
                    continue

                rank = int(rank_el.inner_text().strip()) if rank_el else len(rows) + 1
                title = title_el.inner_text().strip()
                href = title_el.get_attribute('href')
                game_id = href.split('/')[-1] if href else None
                value_text = value_el.inner_text().strip() if value_el else ""

                rows.append({
                    'rank': rank,
                    'title': title,
                    'game_id': game_id,
                    'value': value_text,
                })
            except Exception:
                continue
        return rows

    def scrape(self) -> list[ScrapedGame]:
        print(f"Scraping {self.SOURCE_NAME}...")

        try:
            self.page.goto(self.BASE_URL, wait_until="domcontentloaded", timeout=60000)
            time.sleep(5)

            table = self._find_table()
            if not table:
                print(f"  Could not find table with header '{self.TABLE_HEADER}'")
                return []

            rows = self._parse_table_rows(table)
            games = self._process_rows(rows)

            print(f"  Found {len(games)} games")
            return games[:self.MAX_GAMES]

        except Exception as e:
            print(f"  Error: {e}")
            import traceback
            traceback.print_exc()
            return []

    def _process_rows(self, rows: list[dict]) -> list[ScrapedGame]:
        """Process rows into ScrapedGame objects. Override in subclasses."""
        raise NotImplementedError


class HLTBCompletedScraper(HLTBBaseScraper):
    """Scrapes HLTB Most Completed games."""

    SOURCE_ID = "hltb_completed"
    SOURCE_NAME = "HLTB (Most Completed)"
    SOURCE_COLOR = "#4B9CD3"

    TABLE_HEADER = "Most Completed"
    VALUE_COLUMN = "Beat"

    def _process_rows(self, rows: list[dict]) -> list[ScrapedGame]:
        games = []
        for row in rows:
            beat_count = parse_count(row['value'])
            games.append(ScrapedGame(
                title=row['title'],
                rank=row['rank'],
                plays=beat_count,  # Using plays for completion count
            ))
        return games


class HLTBReviewsScraper(HLTBBaseScraper):
    """Scrapes HLTB Most Reviewed games."""

    SOURCE_ID = "hltb_reviews"
    SOURCE_NAME = "HLTB (Most Reviews)"
    SOURCE_COLOR = "#5BA3C6"

    TABLE_HEADER = "Most Reviews"
    VALUE_COLUMN = "Reviews"

    def _process_rows(self, rows: list[dict]) -> list[ScrapedGame]:
        games = []
        for row in rows:
            review_count = parse_count(row['value'])
            games.append(ScrapedGame(
                title=row['title'],
                rank=row['rank'],
                plays=review_count,  # Using plays for review count
            ))
        return games


class HLTBRatingScraper(HLTBBaseScraper):
    """Scrapes HLTB Best Rated games, filtered by minimum completions."""

    SOURCE_ID = "hltb_rating"
    SOURCE_NAME = "HLTB (Best Rated)"
    SOURCE_COLOR = "#6CADB9"

    TABLE_HEADER = "Best Rated"
    VALUE_COLUMN = "Score"

    MIN_COMPLETIONS = 300

    def _get_game_completions(self, game_id: str) -> int:
        """Fetch completion count for a specific game."""
        cache_key = f"completions:{game_id}"
        cached = self.get_cached(cache_key)
        if cached is not None:
            return cached

        try:
            url = f"https://howlongtobeat.com/game/{game_id}"
            self.page.goto(url, wait_until="domcontentloaded", timeout=30000)
            time.sleep(1)

            # Look for "Beat" count on the game page
            # Format is "40.4K Beat" (number before Beat)
            page_text = self.page.inner_text('body')

            beat_match = re.search(r'(\d+\.?\d*[KkMm]?)\s*Beat', page_text)
            if beat_match:
                count = parse_count(beat_match.group(1))
                self.set_cached(cache_key, count)
                return count

            self.set_cached(cache_key, 0)
            return 0

        except Exception as e:
            print(f"    Error fetching completions for game {game_id}: {e}")
            return 0

    def _process_rows(self, rows: list[dict]) -> list[ScrapedGame]:
        games = []
        checked = 0
        filtered = 0
        total = len(rows)

        for row in rows:
            # Parse the score (0-100)
            try:
                score = int(row['value'])
            except (ValueError, TypeError):
                continue

            # Check completion count
            game_id = row['game_id']
            if game_id:
                checked += 1
                print(f"  [{checked}/{total}] Checking {row['title'][:40]}...", end=" ", flush=True)
                completions = self._get_game_completions(game_id)

                if completions < self.MIN_COMPLETIONS:
                    print(f"SKIP ({completions} < {self.MIN_COMPLETIONS})")
                    filtered += 1
                    continue
                else:
                    print(f"OK ({completions} completions)")

            # Convert score from 0-100 to 0-5 scale for consistency
            rating = score / 20.0

            games.append(ScrapedGame(
                title=row['title'],
                rank=len(games) + 1,  # Re-rank after filtering
                rating=rating,
            ))

        print(f"  Checked {checked} games, filtered {filtered} with < {self.MIN_COMPLETIONS} completions")
        return games
