"""Steam250 scraper - scrapes top rated and most reviewed games."""

import time

from . import BaseScraper, ScrapedGame


class Steam250BaseScraper(BaseScraper):
    """Base class for Steam250 scrapers."""

    MAX_GAMES = 200

    # Override in subclasses
    BASE_URL = ""

    # Navigation items to skip
    SKIP_TITLES = {"Steam Top 250", "Club 250", "Steam 250", "Rankings", "Tags", "Deals", "Dates", "Most Reviewed 250", "Top 250"}

    def scrape(self) -> list[ScrapedGame]:
        print(f"Scraping {self.SOURCE_NAME}...")

        try:
            self.page.goto(self.BASE_URL, wait_until="domcontentloaded", timeout=60000)
            time.sleep(3)

            games = []
            seen_titles = set()

            elements = self.page.query_selector_all('[data-title]')

            for el in elements:
                if len(games) >= self.MAX_GAMES:
                    break

                try:
                    title = el.get_attribute('data-title')
                    if not title or title in seen_titles or title in self.SKIP_TITLES:
                        continue

                    seen_titles.add(title)
                    games.append(ScrapedGame(
                        title=title,
                        rank=len(games) + 1,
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


class Steam250Top250Scraper(Steam250BaseScraper):
    """Scrapes Steam250 Top 250 games."""

    SOURCE_ID = "steam250_top250"
    SOURCE_NAME = "Steam250 (Top 250)"
    SOURCE_COLOR = "#1E3A5F"

    BASE_URL = "https://steam250.com/top250"


class Steam250ReviewsScraper(Steam250BaseScraper):
    """Scrapes Steam250 Most Reviewed games."""

    SOURCE_ID = "steam250_reviews"
    SOURCE_NAME = "Steam250 (Reviews)"
    SOURCE_COLOR = "#2E5A8F"

    BASE_URL = "https://steam250.com/reviews"
