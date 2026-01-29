#!/usr/bin/env python3
"""
Video Games Database Builder
Scrapes multiple sources and creates an Excel spreadsheet with game rankings.
"""

import json
import re
import time
from pathlib import Path
from playwright.sync_api import sync_playwright
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

# Cache file for storing plays counts and other metadata
CACHE_FILE = Path(__file__).parent / "games_cache.json"


def load_cache() -> dict:
    """Load the games cache from disk."""
    if CACHE_FILE.exists():
        with open(CACHE_FILE) as f:
            return json.load(f)
    return {"backloggd_plays": {}}


def save_cache(cache: dict):
    """Save the games cache to disk."""
    with open(CACHE_FILE, "w") as f:
        json.dump(cache, f, indent=2)


def scrape_steam250_top250(page):
    """Scrape Steam250 Top 250 games."""
    print("Scraping Steam250 Top 250...")
    page.goto("https://steam250.com/top250", wait_until="domcontentloaded", timeout=60000)
    time.sleep(3)

    games = []

    # Filter out non-game titles (navigation elements)
    skip_titles = {"Steam Top 250", "Club 250", "Steam 250", "Rankings", "Tags", "Deals", "Dates"}

    # Get all title elements with data-title attribute
    elements = page.query_selector_all('[data-title]')

    seen_titles = set()
    rank = 1
    for el in elements:
        try:
            title = el.get_attribute('data-title')
            if title and title not in seen_titles and title not in skip_titles:
                seen_titles.add(title)
                games.append({"rank": rank, "title": title})
                rank += 1
        except Exception as e:
            continue

    print(f"  Found {len(games)} games")
    return games


def scrape_steam250_reviews(page):
    """Scrape Steam250 Most Reviewed games."""
    print("Scraping Steam250 Reviews...")
    page.goto("https://steam250.com/reviews", wait_until="domcontentloaded", timeout=60000)
    time.sleep(3)

    games = []

    # Filter out non-game titles (navigation elements)
    skip_titles = {"Steam Top 250", "Club 250", "Steam 250", "Rankings", "Tags", "Deals", "Dates"}

    elements = page.query_selector_all('[data-title]')

    seen_titles = set()
    rank = 1
    for el in elements:
        try:
            title = el.get_attribute('data-title')
            if title and title not in seen_titles and title not in skip_titles:
                seen_titles.add(title)
                games.append({"rank": rank, "title": title})
                rank += 1
        except Exception as e:
            continue

    print(f"  Found {len(games)} games")
    return games


def parse_plays_count(plays_text: str) -> int:
    """Parse plays count from text like '73K' or '1.2K' to integer."""
    plays_text = plays_text.strip().upper()
    multiplier = 1
    if plays_text.endswith('K'):
        multiplier = 1000
        plays_text = plays_text[:-1]
    elif plays_text.endswith('M'):
        multiplier = 1000000
        plays_text = plays_text[:-1]
    try:
        return int(float(plays_text) * multiplier)
    except ValueError:
        return 0


def get_backloggd_game_stats(page, game_url: str) -> dict:
    """Fetch plays count and rating from a Backloggd game detail page."""
    stats = {"plays": 0, "rating": None}
    try:
        page.goto(f"https://backloggd.com{game_url}", wait_until="domcontentloaded", timeout=30000)
        time.sleep(1)

        stats_text = page.inner_text('body')

        # Look for "Plays: XXK" pattern
        plays_match = re.search(r'Plays[:\s]+(\d+\.?\d*[KkMm]?)', stats_text)
        if plays_match:
            stats["plays"] = parse_plays_count(plays_match.group(1))

        # Look for "Avg Rating: X.X" or similar pattern
        rating_match = re.search(r'(?:Avg\s*)?Rating[:\s]+(\d+\.?\d*)\s*(?:/\s*5)?', stats_text, re.IGNORECASE)
        if rating_match:
            stats["rating"] = float(rating_match.group(1))

        return stats
    except Exception as e:
        print(f"    Error fetching stats for {game_url}: {e}")
        return stats


def scrape_backloggd(page, sort_type="rating", min_plays=3000, cache=None):
    """Scrape Backloggd games by rating or popularity, filtering by minimum plays."""
    print(f"Scraping Backloggd ({sort_type}, min {min_plays} plays)...")

    if cache is None:
        cache = load_cache()

    plays_cache = cache.setdefault("backloggd_plays", {})

    if sort_type == "rating":
        base_url = "https://backloggd.com/games/lib/rating/category:main_game/"
    else:
        base_url = "https://backloggd.com/games/lib/popular/category:main_game/"

    try:
        candidates = []  # (title, url) pairs
        seen = set()
        max_pages = 5  # Get top ~300 games (60 per page)

        # First pass: collect game URLs
        for page_num in range(1, max_pages + 1):
            url = f"{base_url}?page={page_num}" if page_num > 1 else base_url
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            time.sleep(2)

            # Get game cards with links
            game_cards = page.query_selector_all('a[href^="/games/"]')

            for card in game_cards:
                try:
                    href = card.get_attribute('href')
                    # Skip non-game links
                    if not href or '/games/lib/' in href or href == '/games/':
                        continue

                    title_el = card.query_selector('div.game-text-centered')
                    if title_el:
                        title = title_el.inner_text().strip()
                    else:
                        # Try getting title from the card itself
                        title = card.inner_text().strip()

                    if title and title not in seen and href not in seen:
                        seen.add(title)
                        seen.add(href)
                        candidates.append((title, href))
                except:
                    continue

        print(f"  Found {len(candidates)} candidates, checking plays count...")

        # Second pass: filter by plays count (using cache when available)
        games = []
        cache_hits = 0
        cache_misses = 0

        for title, game_url in candidates:
            # Check cache first
            if game_url in plays_cache and isinstance(plays_cache[game_url], dict):
                stats = plays_cache[game_url]
                cache_hits += 1
            else:
                stats = get_backloggd_game_stats(page, game_url)
                plays_cache[game_url] = stats
                cache_misses += 1
                # Save cache periodically
                if cache_misses % 10 == 0:
                    save_cache(cache)

            plays = stats.get("plays", 0)
            rating = stats.get("rating")

            if plays >= min_plays:
                games.append({
                    "rank": len(games) + 1,
                    "title": title,
                    "plays": plays,
                    "rating": rating
                })
                rating_str = f", rating {rating}" if rating else ""
                print(f"    ✓ {title}: {plays:,} plays{rating_str}")
            else:
                print(f"    ✗ {title}: {plays:,} plays (below {min_plays})")

        # Save final cache
        save_cache(cache)
        print(f"  Cache stats: {cache_hits} hits, {cache_misses} misses")
        print(f"  Final count: {len(games)} games with >= {min_plays} plays")
        return games
    except Exception as e:
        print(f"  Error: {e}")
        return []


def scrape_steamdb_ratings(page):
    """Scrape SteamDB game ratings."""
    print("Scraping SteamDB Ratings...")
    try:
        page.goto("https://steamdb.info/stats/gameratings/", wait_until="domcontentloaded", timeout=60000)
        time.sleep(5)

        games = []

        # SteamDB uses a table with app links
        rows = page.query_selector_all('table tbody tr')

        for i, row in enumerate(rows, 1):
            try:
                # Game name is usually in a link
                link = row.query_selector('a[href*="/app/"]')
                if link:
                    title = link.inner_text().strip()

                    # Try to get rating percentage
                    cells = row.query_selector_all('td')
                    rating = ""
                    for cell in cells:
                        text = cell.inner_text().strip()
                        if '%' in text:
                            rating = text
                            break

                    if title:
                        games.append({"rank": i, "title": title, "rating": rating})
            except Exception:
                continue

        print(f"  Found {len(games)} games")
        return games
    except Exception as e:
        print(f"  Error: {e}")
        return []


def scrape_grouvee(page):
    """Scrape Grouvee top games."""
    print("Scraping Grouvee Top Games...")
    page.goto("https://www.grouvee.com/games/top/", wait_until="domcontentloaded", timeout=60000)
    time.sleep(3)

    games = []

    # Scroll to load more games
    for _ in range(10):
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        time.sleep(0.5)

    # Get game items - title is in a.title-link, rank in span.order-badge
    game_containers = page.query_selector_all('div.mb-3.border-bottom')

    for container in game_containers:
        try:
            title_el = container.query_selector('a.title-link')
            rank_el = container.query_selector('span.order-badge')
            rating_el = container.query_selector('div.mb-2')

            if title_el:
                title = title_el.inner_text().strip()
                rank = rank_el.inner_text().strip() if rank_el else str(len(games) + 1)
                rating = ""
                if rating_el:
                    rating_text = rating_el.inner_text()
                    match = re.search(r'[\d.]+', rating_text)
                    if match:
                        rating = match.group()

                games.append({
                    "rank": int(rank) if rank.isdigit() else len(games) + 1,
                    "title": title,
                    "rating": rating
                })
        except Exception as e:
            continue

    print(f"  Found {len(games)} games")
    return games


def scrape_hltb(page):
    """Scrape HowLongToBeat stats."""
    print("Scraping HLTB Stats...")
    try:
        page.goto("https://howlongtobeat.com/stats", wait_until="domcontentloaded", timeout=60000)
        time.sleep(5)

        games = []

        # HLTB might have various structures
        # Look for game links
        links = page.query_selector_all('a[href*="/game/"]')

        seen = set()
        rank = 1
        for link in links:
            try:
                title = link.inner_text().strip()
                if title and title not in seen and len(title) > 1:
                    seen.add(title)
                    games.append({"rank": rank, "title": title})
                    rank += 1
            except:
                continue

        print(f"  Found {len(games)} games")
        return games
    except Exception as e:
        print(f"  Error: {e}")
        return []


def scrape_gamalytic(page, sort_by="copies"):
    """Scrape Gamalytic game list."""
    print(f"Scraping Gamalytic ({sort_by})...")

    if sort_by == "copies":
        url = "https://gamalytic.com/game-list?sort_model=%5B%7B%22field%22%3A%22copiesSold%22%2C%22sort%22%3A%22desc%22%7D%5D"
    else:
        url = "https://gamalytic.com/game-list?sort_model=%5B%7B%22field%22%3A%22revenue%22%2C%22sort%22%3A%22desc%22%7D%5D"

    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        time.sleep(5)

        games = []
        seen = set()
        max_pages = 15  # ~19 games per page, so 15 pages = ~285 games

        for page_num in range(max_pages):
            # Get current games on page
            links = page.query_selector_all('a[href^="/game/"]')

            for link in links:
                try:
                    title = link.get_attribute('aria-label')
                    if not title:
                        title = link.inner_text().strip()

                    if title and title not in seen:
                        seen.add(title)
                        games.append({
                            "rank": len(games) + 1,
                            "title": title
                        })
                except:
                    continue

            # Try to go to next page
            next_button = page.query_selector('button[aria-label="Go to next page"]:not([disabled])')
            if next_button:
                next_button.click()
                time.sleep(2)
            else:
                break

        print(f"  Found {len(games)} games")
        return games
    except Exception as e:
        print(f"  Error: {e}")
        return []


def scrape_steam_f2p_topsellers(page):
    """Scrape Steam Free to Play Top Sellers."""
    print("Scraping Steam F2P Top Sellers...")

    try:
        page.goto("https://store.steampowered.com/genre/Free%20to%20Play/?flavor=contenthub_topsellers", wait_until="domcontentloaded", timeout=60000)
        time.sleep(3)

        games = []
        seen = set()

        # Scroll to load more games
        for _ in range(5):
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            time.sleep(1)

        # Try different selectors for game titles
        elements = page.query_selector_all('a.search_result_row, div.search_result_row, [class*="StoreSaleWidgetTitle"]')

        for el in elements:
            try:
                title_el = el.query_selector('span.title, [class*="title"], [class*="Title"]')
                if title_el:
                    title = title_el.inner_text().strip()
                else:
                    title = el.inner_text().strip().split('\n')[0]

                if title and title not in seen and len(title) > 2:
                    seen.add(title)
                    games.append({
                        "rank": len(games) + 1,
                        "title": title
                    })
            except:
                continue

        print(f"  Found {len(games)} games")
        return games
    except Exception as e:
        print(f"  Error: {e}")
        return []


def scrape_wikipedia_bestselling(page):
    """Scrape Wikipedia best-selling video games."""
    print("Scraping Wikipedia Best-Selling Games...")
    page.goto("https://en.wikipedia.org/wiki/List_of_best-selling_video_games", wait_until="domcontentloaded", timeout=60000)
    time.sleep(2)

    games = []

    # Find the main table - it has the sortable class
    tables = page.query_selector_all('table.wikitable.sortable')

    for table in tables:
        rows = table.query_selector_all('tbody tr')

        for row in rows:
            try:
                cells = row.query_selector_all('td')
                header = row.query_selector('th')

                if header and cells and len(cells) >= 1:
                    # Title is in th with a link
                    title_link = header.query_selector('a')
                    if title_link:
                        title = title_link.inner_text().strip()
                    else:
                        title = header.inner_text().strip()

                    # First td has rank (if not, use position)
                    rank_cell = cells[0] if cells else None
                    rank_text = rank_cell.inner_text().strip() if rank_cell else ""

                    # Second td has copies sold
                    copies_cell = cells[0] if len(cells) > 0 else None
                    copies = copies_cell.inner_text().strip() if copies_cell else ""

                    # Skip header rows
                    if title and not title.lower().startswith('title') and not title.lower().startswith('game'):
                        games.append({
                            "rank": len(games) + 1,
                            "title": title,
                            "copies_sold": copies + " million" if copies.isdigit() else copies
                        })
            except Exception as e:
                continue

    print(f"  Found {len(games)} games")
    return games


def scrape_wikipedia_franchises(page):
    """Scrape Wikipedia best-selling video game franchises."""
    print("Scraping Wikipedia Best-Selling Franchises...")
    page.goto("https://en.wikipedia.org/wiki/List_of_best-selling_video_game_franchises", wait_until="domcontentloaded", timeout=60000)
    time.sleep(2)

    games = []

    # Find the main table
    tables = page.query_selector_all('table.wikitable.sortable')

    for table in tables:
        rows = table.query_selector_all('tbody tr')

        for row in rows:
            try:
                cells = row.query_selector_all('td')
                header = row.query_selector('th')

                if header and cells and len(cells) >= 1:
                    # Title is in th with a link
                    title_link = header.query_selector('a')
                    if title_link:
                        title = title_link.inner_text().strip()
                    else:
                        title = header.inner_text().strip()

                    # Skip header rows
                    if title and not title.lower().startswith('franchise') and not title.lower().startswith('title'):
                        games.append({
                            "rank": len(games) + 1,
                            "title": title
                        })
            except Exception as e:
                continue

    print(f"  Found {len(games)} games")
    return games


def normalize_title(title):
    """Normalize game title for matching."""
    title = title.lower().strip()
    # Remove common suffixes
    title = re.sub(r'\s*[-:]\s*(definitive|complete|goty|game of the year|remastered|enhanced|special)\s*edition.*$', '', title, flags=re.I)
    title = re.sub(r'\s*\([^)]*\)\s*$', '', title)
    title = re.sub(r'[™®©]', '', title)
    title = re.sub(r'\s+', ' ', title)
    return title.strip()


def create_spreadsheet(data, output_path):
    """Create Excel spreadsheet with all data."""
    print("\nCreating spreadsheet...")

    wb = Workbook()

    # Styles
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    header_alignment = Alignment(horizontal="center", vertical="center")

    # Dark theme - black background, white text
    cell_font = Font(color="FFFFFF")
    cell_fill = PatternFill(start_color="000000", end_color="000000", fill_type="solid")

    thin_border = Border(
        left=Side(style='thin', color="444444"),
        right=Side(style='thin', color="444444"),
        top=Side(style='thin', color="444444"),
        bottom=Side(style='thin', color="444444")
    )

    # Played column styling
    played_fill = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")

    # Create individual source sheets
    source_sheets = {
        "Backloggd Rating": data.get("backloggd_rating", []),
        "Backloggd Popular": data.get("backloggd_popular", []),
        "Steam250 Top 250": data.get("steam250_top250", []),
        "Steam250 Reviews": data.get("steam250_reviews", []),
        "SteamDB": data.get("steamdb", []),
        "Grouvee": data.get("grouvee", []),
        "HLTB": data.get("hltb", []),
        "Gamalytic Copies": data.get("gamalytic_copies", []),
        "Gamalytic Revenue": data.get("gamalytic_revenue", []),
        "Steam F2P": data.get("steam_f2p", []),
        "Wikipedia Games": data.get("wikipedia", []),
        "Wikipedia Franchises": data.get("wikipedia_franchises", []),
    }

    for sheet_name, games in source_sheets.items():
        if not games:
            continue

        ws = wb.create_sheet(title=sheet_name[:31])

        # Headers
        headers = ["Rank", "Title"]
        if games and "rating" in games[0]:
            headers.append("Rating")
        if games and "copies_sold" in games[0]:
            headers.append("Copies Sold")
        if games and "revenue" in games[0]:
            headers.append("Revenue")

        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=header)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = header_alignment
            cell.border = thin_border

        # Data rows
        for row_num, game in enumerate(games, 2):
            cell = ws.cell(row=row_num, column=1, value=game.get("rank", row_num - 1))
            cell.border = thin_border
            cell.font = cell_font
            cell.fill = cell_fill

            cell = ws.cell(row=row_num, column=2, value=game.get("title", ""))
            cell.border = thin_border
            cell.font = cell_font
            cell.fill = cell_fill

            col = 3
            if "Rating" in headers:
                cell = ws.cell(row=row_num, column=col, value=game.get("rating", ""))
                cell.border = thin_border
                cell.font = cell_font
                cell.fill = cell_fill
                col += 1
            if "Copies Sold" in headers:
                cell = ws.cell(row=row_num, column=col, value=game.get("copies_sold", ""))
                cell.border = thin_border
                cell.font = cell_font
                cell.fill = cell_fill
                col += 1
            if "Revenue" in headers:
                cell = ws.cell(row=row_num, column=col, value=game.get("revenue", ""))
                cell.border = thin_border
                cell.font = cell_font
                cell.fill = cell_fill

        # Adjust column widths
        ws.column_dimensions['A'].width = 8
        ws.column_dimensions['B'].width = 50
        for col in range(3, len(headers) + 1):
            ws.column_dimensions[get_column_letter(col)].width = 15

        # Freeze header row
        ws.freeze_panes = 'A2'

    # Create Main sheet with all games combined
    ws_main = wb.create_sheet(title="Main", index=0)

    # Collect all unique games
    all_games = {}
    source_columns = [
        "Backloggd Rat", "Backloggd Pop",
        "Steam250 Top", "Steam250 Rev",
        "SteamDB", "Grouvee", "HLTB",
        "Gamalytic Cop", "Gamalytic Rev",
        "Steam F2P", "Wiki Games", "Wiki Franch"
    ]

    source_data_map = [
        ("backloggd_rating", "Backloggd Rat"),
        ("backloggd_popular", "Backloggd Pop"),
        ("steam250_top250", "Steam250 Top"),
        ("steam250_reviews", "Steam250 Rev"),
        ("steamdb", "SteamDB"),
        ("grouvee", "Grouvee"),
        ("hltb", "HLTB"),
        ("gamalytic_copies", "Gamalytic Cop"),
        ("gamalytic_revenue", "Gamalytic Rev"),
        ("steam_f2p", "Steam F2P"),
        ("wikipedia", "Wiki Games"),
        ("wikipedia_franchises", "Wiki Franch"),
    ]

    for source_key, source_name in source_data_map:
        for game in data.get(source_key, []):
            title = game.get("title", "")
            normalized = normalize_title(title)

            if normalized not in all_games:
                all_games[normalized] = {
                    "title": title,
                    "sources": {}
                }

            all_games[normalized]["sources"][source_name] = game.get("rank", "")

    # Main sheet headers
    main_headers = ["Title", "Played", "Avg Rank"] + source_columns
    for col, header in enumerate(main_headers, 1):
        cell = ws_main.cell(row=1, column=col, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_alignment
        cell.border = thin_border

    # Calculate average ranking for each game
    for game_data in all_games.values():
        ranks = [r for r in game_data["sources"].values() if isinstance(r, int) or (isinstance(r, str) and r.isdigit())]
        ranks = [int(r) for r in ranks]
        if ranks:
            game_data["avg_rank"] = sum(ranks) / len(ranks)
        else:
            game_data["avg_rank"] = 9999  # No ranking data

    # Sort games by average ranking (lower is better)
    sorted_games = sorted(
        all_games.values(),
        key=lambda x: (x["avg_rank"], x["title"].lower())
    )

    # Add games to main sheet
    for row_num, game_data in enumerate(sorted_games, 2):
        cell = ws_main.cell(row=row_num, column=1, value=game_data["title"])
        cell.border = thin_border
        cell.font = cell_font
        cell.fill = cell_fill

        cell = ws_main.cell(row=row_num, column=2, value="")  # Played column
        cell.border = thin_border
        cell.font = cell_font
        cell.fill = cell_fill

        # Average rank column
        avg_rank = game_data.get("avg_rank", 9999)
        cell = ws_main.cell(row=row_num, column=3, value=round(avg_rank, 1) if avg_rank < 9999 else "")
        cell.border = thin_border
        cell.font = cell_font
        cell.fill = cell_fill

        for col, source_name in enumerate(source_columns, 4):
            rank = game_data["sources"].get(source_name, "")
            cell = ws_main.cell(row=row_num, column=col, value=rank)
            cell.border = thin_border
            cell.font = cell_font
            cell.fill = cell_fill

    # Adjust main sheet column widths
    ws_main.column_dimensions['A'].width = 50
    ws_main.column_dimensions['B'].width = 10
    ws_main.column_dimensions['C'].width = 10  # Avg Rank
    for col in range(4, len(main_headers) + 1):
        ws_main.column_dimensions[get_column_letter(col)].width = 14

    # Freeze header row and first three columns
    ws_main.freeze_panes = 'D2'

    # Remove default sheet if it exists
    if "Sheet" in wb.sheetnames:
        del wb["Sheet"]

    # Save workbook
    wb.save(output_path)
    print(f"Spreadsheet saved to: {output_path}")
    return output_path


def main():
    output_path = Path(__file__).parent / "video_games_database.xlsx"
    data = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            viewport={"width": 1920, "height": 1080}
        )
        page = context.new_page()

        # Scrape all sources
        try:
            data["backloggd_rating"] = scrape_backloggd(page, "rating")
        except Exception as e:
            print(f"  Error: {e}")
            data["backloggd_rating"] = []

        try:
            data["backloggd_popular"] = scrape_backloggd(page, "popular")
        except Exception as e:
            print(f"  Error: {e}")
            data["backloggd_popular"] = []

        try:
            data["steam250_top250"] = scrape_steam250_top250(page)
        except Exception as e:
            print(f"  Error: {e}")
            data["steam250_top250"] = []

        try:
            data["steam250_reviews"] = scrape_steam250_reviews(page)
        except Exception as e:
            print(f"  Error: {e}")
            data["steam250_reviews"] = []

        try:
            data["steamdb"] = scrape_steamdb_ratings(page)
        except Exception as e:
            print(f"  Error: {e}")
            data["steamdb"] = []

        try:
            data["grouvee"] = scrape_grouvee(page)
        except Exception as e:
            print(f"  Error: {e}")
            data["grouvee"] = []

        try:
            data["hltb"] = scrape_hltb(page)
        except Exception as e:
            print(f"  Error: {e}")
            data["hltb"] = []

        try:
            data["gamalytic_copies"] = scrape_gamalytic(page, "copies")
        except Exception as e:
            print(f"  Error: {e}")
            data["gamalytic_copies"] = []

        try:
            data["gamalytic_revenue"] = scrape_gamalytic(page, "revenue")
        except Exception as e:
            print(f"  Error: {e}")
            data["gamalytic_revenue"] = []

        try:
            data["steam_f2p"] = scrape_steam_f2p_topsellers(page)
        except Exception as e:
            print(f"  Error: {e}")
            data["steam_f2p"] = []

        try:
            data["wikipedia"] = scrape_wikipedia_bestselling(page)
        except Exception as e:
            print(f"  Error: {e}")
            data["wikipedia"] = []

        try:
            data["wikipedia_franchises"] = scrape_wikipedia_franchises(page)
        except Exception as e:
            print(f"  Error: {e}")
            data["wikipedia_franchises"] = []

        browser.close()

    # Save raw data as JSON for debugging
    json_path = Path(__file__).parent / "scraped_data.json"
    with open(json_path, "w") as f:
        json.dump(data, f, indent=2)
    print(f"\nRaw data saved to: {json_path}")

    # Create spreadsheet
    create_spreadsheet(data, output_path)

    # Summary
    print("\n=== Summary ===")
    for source, games in data.items():
        print(f"{source}: {len(games)} games")


if __name__ == "__main__":
    main()
