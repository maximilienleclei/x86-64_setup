"""Grouvee scraper - scrapes top-rated games from Grouvee."""

import re
import time

from . import BaseScraper, ScrapedGame


class GrouveeScraper(BaseScraper):
    """Scrapes Grouvee Top 250 games."""

    SOURCE_ID = "grouvee"
    SOURCE_NAME = "Grouvee"
    SOURCE_COLOR = "#6B5B95"

    BASE_URL = "https://www.grouvee.com/games/top/"
    MAX_GAMES = 200

    def scrape(self) -> list[ScrapedGame]:
        print(f"Scraping {self.SOURCE_NAME}...")

        try:
            self.page.goto(self.BASE_URL, wait_until="domcontentloaded", timeout=60000)
            time.sleep(3)

            # Scroll to load all games (lazy loading)
            for _ in range(10):
                self.page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                time.sleep(0.5)

            games = []

            # Get game containers
            game_containers = self.page.query_selector_all('div.mb-3.border-bottom')

            for container in game_containers:
                if len(games) >= self.MAX_GAMES:
                    break

                try:
                    title_el = container.query_selector('a.title-link')
                    rank_el = container.query_selector('span.order-badge')

                    if not title_el:
                        continue

                    title = title_el.inner_text().strip()
                    if not title:
                        continue

                    # Get rank
                    rank = len(games) + 1
                    if rank_el:
                        rank_text = rank_el.inner_text().strip()
                        if rank_text.isdigit():
                            rank = int(rank_text)

                    # Get rating and ratings count from container text
                    container_text = container.inner_text()

                    # Get average rating
                    rating = None
                    rating_match = re.search(r'Average rating:\s*([\d.]+)', container_text)
                    if rating_match:
                        try:
                            rating = float(rating_match.group(1))
                        except ValueError:
                            pass

                    # Get number of ratings
                    ratings_count = None
                    count_match = re.search(r'Number of ratings:\s*([\d,]+)', container_text)
                    if count_match:
                        try:
                            ratings_count = int(count_match.group(1).replace(',', ''))
                        except ValueError:
                            pass

                    games.append(ScrapedGame(
                        title=title,
                        rank=rank,
                        rating=rating,
                        plays=ratings_count,  # Using plays field for rating count
                    ))

                except Exception as e:
                    continue

            print(f"  Found {len(games)} games")
            return games

        except Exception as e:
            print(f"  Error: {e}")
            import traceback
            traceback.print_exc()
            return []
