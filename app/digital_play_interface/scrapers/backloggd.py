"""Backloggd scraper - scrapes game ratings and popularity."""

import json
import re
import time

from . import BaseScraper, ScrapedGame, parse_count


class BackloggdRatingScraper(BaseScraper):
    """Scrapes Backloggd games sorted by rating."""

    SOURCE_ID = "backloggd_rating"
    SOURCE_NAME = "Backloggd (Rating)"
    SOURCE_COLOR = "#E91E63"

    BASE_URL = "https://backloggd.com/games/lib/rating/category:main_game/"
    MIN_PLAYS = 3000
    MAX_PAGES = 5
    MAX_GAMES = 200

    def scrape(self) -> list[ScrapedGame]:
        if self.MIN_PLAYS > 0:
            print(f"Scraping {self.SOURCE_NAME} (min {self.MIN_PLAYS} plays)...")
        else:
            print(f"Scraping {self.SOURCE_NAME}...")

        candidates = self._collect_game_urls()
        print(f"  Found {len(candidates)} candidates, checking plays count...")

        games = self._filter_by_plays(candidates)
        print(f"  Final count: {len(games)} games with >= {self.MIN_PLAYS} plays")

        return games

    def _collect_game_urls(self) -> list[tuple[str, str]]:
        """First pass: collect game titles and URLs from listing pages."""
        candidates = []
        seen = set()

        for page_num in range(1, self.MAX_PAGES + 1):
            print(f"  Fetching page {page_num}/{self.MAX_PAGES}...")
            url = f"{self.BASE_URL}?page={page_num}" if page_num > 1 else self.BASE_URL
            self.page.goto(url, wait_until="domcontentloaded", timeout=60000)
            time.sleep(2)

            # Game cards are div.card.game-cover containing link and title
            game_cards = self.page.query_selector_all('div.card.game-cover')

            for card in game_cards:
                try:
                    # Get the game link
                    link = card.query_selector('a[href^="/games/"]')
                    if not link:
                        continue

                    href = link.get_attribute('href')
                    if not href or '/games/lib/' in href or href == '/games/':
                        continue

                    # Get the title
                    title_el = card.query_selector('div.game-text-centered')
                    if title_el:
                        title = title_el.inner_text().strip()
                    else:
                        # Fallback: try img alt attribute
                        img = card.query_selector('img')
                        title = img.get_attribute('alt') if img else None

                    if title and title not in seen and href not in seen:
                        seen.add(title)
                        seen.add(href)
                        candidates.append((title, href))
                except:
                    continue

        return candidates

    def _filter_by_plays(self, candidates: list[tuple[str, str]]) -> list[ScrapedGame]:
        """Second pass: fetch stats and filter by plays count."""
        games = []
        cache_hits = 0
        cache_misses = 0
        total = len(candidates)

        for i, (title, game_url) in enumerate(candidates, 1):
            cache_key = f"stats:{game_url}"
            cached_stats = self.get_cached(cache_key)

            if cached_stats and isinstance(cached_stats, dict):
                stats = cached_stats
                cache_hits += 1
                source = "cached"
            else:
                stats = self._fetch_game_stats(game_url)
                self.set_cached(cache_key, stats)
                cache_misses += 1
                source = "fetched"

            plays = stats.get("plays", 0)
            rating = stats.get("rating")

            progress = f"[{i}/{total}]"
            if plays >= self.MIN_PLAYS:
                games.append(ScrapedGame(
                    title=title,
                    rank=len(games) + 1,
                    rating=rating,
                    plays=plays
                ))
                rating_str = f", rating {rating}" if rating else ""
                print(f"  {progress} ✓ {title}: {plays:,} plays{rating_str} ({source})")

                # Stop if we've reached the max
                if len(games) >= self.MAX_GAMES:
                    print(f"  Reached max {self.MAX_GAMES} games, stopping.")
                    break
            elif self.MIN_PLAYS > 0:
                print(f"  {progress} ✗ {title}: {plays:,} plays (below {self.MIN_PLAYS})")

        print(f"  Cache stats: {cache_hits} hits, {cache_misses} misses")
        return games

    def _fetch_game_stats(self, game_url: str) -> dict:
        """Fetch plays count and rating from a game detail page."""
        stats = {"plays": 0, "rating": None}
        try:
            self.page.goto(f"https://backloggd.com{game_url}", wait_until="domcontentloaded", timeout=30000)
            time.sleep(2)  # Longer delay to avoid rate limiting

            # Get plays count from visible text
            stats_text = self.page.inner_text('body')

            # Check if we got blocked or hit an error page
            if "404" in stats_text[:500] or "error" in stats_text[:500].lower():
                print(f"      Warning: possible error page for {game_url}")

            plays_match = re.search(r'Plays[\s\n]+(\d+\.?\d*[KkMm]?)', stats_text)
            if plays_match:
                stats["plays"] = parse_count(plays_match.group(1))
            else:
                print(f"      Warning: no plays found for {game_url}")

            # Get precise rating from schema.org JSON-LD
            schema_scripts = self.page.query_selector_all('script[type="application/ld+json"]')
            for script in schema_scripts:
                try:
                    data = json.loads(script.inner_text())
                    if isinstance(data, dict) and "aggregateRating" in data:
                        rating_value = data["aggregateRating"].get("ratingValue")
                        if rating_value:
                            stats["rating"] = round(float(rating_value), 2)
                            break
                except (json.JSONDecodeError, KeyError, TypeError):
                    continue

            return stats
        except Exception as e:
            print(f"    Error fetching stats for {game_url}: {e}")
            return stats


class BackloggdPopularityScraper(BackloggdRatingScraper):
    """Scrapes Backloggd games sorted by popularity."""

    SOURCE_ID = "backloggd_popularity"
    SOURCE_NAME = "Backloggd (Popularity)"
    SOURCE_COLOR = "#9C27B0"

    BASE_URL = "https://backloggd.com/games/lib/popular/category:main_game/"
    MIN_PLAYS = 0  # No filter - already sorted by popularity
    MAX_GAMES = 200
