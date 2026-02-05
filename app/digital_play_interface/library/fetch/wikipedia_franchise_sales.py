"""Scrape Wikipedia best-selling video game franchises.

Unlike other scrapers that output individual games, this outputs franchise data
with pattern matching rules. The merge step uses these patterns to assign
franchise ranks to individual games.

Output format:
    [{"franchise": str, "rank": int, "patterns": list[str]}, ...]
"""

import json
import re
import time
from pathlib import Path

URL = "https://en.wikipedia.org/wiki/List_of_best-selling_video_game_franchises"
MAX_FRANCHISES = 100

OUTPUT_FILE = Path(__file__).with_suffix(".json")

# Manual mapping: franchise name -> list of lowercase patterns to match game titles
# Patterns are matched as substrings (case-insensitive)
# Only includes the 50 franchises from Wikipedia's best-selling list
FRANCHISE_PATTERNS = {
    "Mario": ["mario", "wario", "yoshi"],
    "Tetris": ["tetris"],
    "Call of Duty": ["call of duty", "cod:"],
    "Pokémon": ["pokemon", "pokémon"],
    "Grand Theft Auto": ["grand theft auto", "gta"],
    "Minecraft": ["minecraft"],
    "FIFA": ["fifa", "ea sports fc"],
    "Assassin's Creed": ["assassin's creed", "assassins creed"],
    "Final Fantasy": ["final fantasy"],
    "Wii": ["wii sports", "wii fit", "wii play", "wii party"],
    "The Sims": ["the sims", "sims 2", "sims 3", "sims 4"],
    "Resident Evil": ["resident evil", "biohazard"],
    "NBA 2K": ["nba 2k"],
    "Madden NFL": ["madden"],
    "Need for Speed": ["need for speed", "nfs"],
    "Sonic the Hedgehog": ["sonic"],
    "The Legend of Zelda": ["zelda", "legend of zelda"],
    "Monster Hunter": ["monster hunter"],
    "Pro Evolution Soccer": ["pro evolution soccer", "pes 20", "efootball"],
    "Red Dead": ["red dead"],
    "Mortal Kombat": ["mortal kombat"],
    "Tomb Raider": ["tomb raider", "lara croft"],
    "Gran Turismo": ["gran turismo"],
    "Bejeweled": ["bejeweled"],
    "Borderlands": ["borderlands"],
    "Tamagotchi": ["tamagotchi"],
    "WWE 2K": ["wwe 2k", "wwe '"],
    "Dragon Quest": ["dragon quest", "dragon warrior"],
    "Just Dance": ["just dance"],
    "Battlefield": ["battlefield"],
    "The Witcher": ["witcher"],
    "Donkey Kong": ["donkey kong"],
    "Halo": ["halo"],
    "Civilization": ["civilization", "sid meier"],
    "The Walking Dead": ["the walking dead"],
    "Worms": ["worms"],
    "Super Smash Bros.": ["smash bros", "super smash"],
    "Counter-Strike": ["counter-strike", "counter strike", "cs:go", "cs2"],
    "Animal Crossing": ["animal crossing"],
    "God of War": ["god of war"],
    "Metal Gear": ["metal gear"],
    "The Oregon Trail": ["oregon trail"],
    "Tekken": ["tekken"],
    "Far Cry": ["far cry"],
    "Street Fighter": ["street fighter"],
    "Kirby": ["kirby"],
    "Destiny": ["destiny"],
    "Overwatch": ["overwatch"],
    "Marvel's Spider-Man": ["spider-man", "spiderman", "spider man"],
    "Pac-Man": ["pac-man", "pacman", "pac man"],
}


def scrape(page) -> list[dict]:
    """Scrape best-selling franchises from Wikipedia."""
    print("Loading Wikipedia franchises page...")
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(3)

    franchises = []
    seen = set()

    # Find the main sortable table
    table = page.query_selector("table.wikitable.sortable")
    if not table:
        print("  Table not found")
        return []

    rows = table.query_selector_all("tbody tr")
    print(f"  Found {len(rows)} rows")

    for row in rows:
        if len(franchises) >= MAX_FRANCHISES:
            break

        try:
            cells = row.query_selector_all("td")
            th = row.query_selector("th")

            # Skip header rows
            if not cells or len(cells) < 2:
                continue

            # Franchise name is usually in th or first td
            if th:
                name_el = th.query_selector("a") or th
                franchise = name_el.inner_text().strip()
            else:
                name_el = cells[0].query_selector("a") or cells[0]
                franchise = name_el.inner_text().strip()

            # Clean up name
            franchise = re.sub(r"\[.*?\]", "", franchise).strip()

            if not franchise or franchise in seen:
                continue

            seen.add(franchise)
            rank = len(franchises) + 1

            # Get patterns for this franchise (or use franchise name as fallback)
            patterns = FRANCHISE_PATTERNS.get(franchise, [franchise.lower()])

            franchises.append({
                "franchise": franchise,
                "rank": rank,
                "patterns": patterns,
            })
            print(f"  [{rank}] {franchise} -> {patterns}")

        except Exception as e:
            continue

    print(f"Final: {len(franchises)} franchises")
    return franchises


def save(franchises: list[dict], min_franchises: int = 10):
    """Save franchise data to JSON.

    Safety: Refuses to save if count is below minimum.
    """
    if len(franchises) < min_franchises:
        print(f"SKIPPED SAVE: Only {len(franchises)} franchises (minimum {min_franchises})")
        return

    # For franchises, we don't do the curr/prev rotation since the list is stable
    # and we mainly care about the patterns for matching
    with open(OUTPUT_FILE, "w") as f:
        json.dump(franchises, f, indent=2)

    print(f"Saved {len(franchises)} franchises to {OUTPUT_FILE}")


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.firefox.launch(headless=True)
        page = browser.new_page()
        franchises = scrape(page)
        save(franchises)
        browser.close()
