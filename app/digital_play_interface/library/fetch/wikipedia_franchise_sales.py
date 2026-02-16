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

URL = "https://en.wikipedia.org/w/index.php?title=List_of_best-selling_video_game_franchises&oldid=1272755120"
MAX_FRANCHISES = 200

OUTPUT_FILE = Path(__file__).with_suffix(".json")

# Manual mapping: franchise name -> list of lowercase patterns to match game titles
# Patterns are matched as substrings (case-insensitive)
# Only includes the 50 franchises from Wikipedia's best-selling list
FRANCHISE_PATTERNS = {
    "Mario": ["donkey", "wario", "yoshi"],
    "Tetris": [],
    "Call of Duty": ["cod"],
    "Pokémon": ["pokemon"],
    "Grand Theft Auto": ["gta"],
    "Minecraft": [],
    "FIFA": ["ea sports fc"],
    "Wii": [],
    "Lego": [],
    "The Sims": ["sims"],
    "Assassin's Creed": ["creed"],
    "Final Fantasy": [],
    "The Legend of Zelda": ["zelda"],
    "Resident Evil": ["biohazard"],
    "Sonic the Hedgehog": ["sonic"],
    "Need for Speed": ["nfs"],
    "NBA 2K": ["nba"],
    "Star Wars": [],
    "Madden NFL": ["madden"],
    "Monster Hunter": [],
    "eFootball": ["pes", "pro evolution soccer"],
    "Tomb Raider": ["lara croft"],
    "WWE 2K": ["wwe"],
    "Red Dead": [],
    "Wizarding World": ["harry potter"],
    "Gran Turismo": [],
    "Battlefield": [],
    "Dragon Quest": ["dragon warrior"],
    "Borderlands": [],
    "Mortal Kombat": [],
    "Tom Clancy's": ["clancy"],
    "Halo": [],
    "Just Dance": [],
    "Animal Crossing": [],
    "Super Smash Bros.": ["smash bros", "super smash"],
    "The Witcher": ["witcher"],
    "Dragon Ball": [],
    "Worms": [],
    "Crash Bandicoot": [],
    "Civilization": ["sid meier"],
    "God of War": [],
    "The Oregon Trail": [],
    "Pac-Man": ["pacman"],
    "Metal Gear": [],
    "The Elder Scrolls": ["elder scrolls"],
    "Spider-Man": ["spiderman"],
    "Tekken": [],
    "Street Fighter": [],
    "Bejeweled": [],
    "Far Cry": [],
    "Diablo": [],
    "Destiny": [],
    "Kirby": [],
    "Uncharted": [],
    "BioShock": [],
    "Megami Tensei": ["smt", "persona"],
    "Mega Man": ["megaman"],
    "Guitar Hero": [],
    "Gears of War": [],
    "Medal of Honor": [],
    "Fallout": [],
    "Dark Souls": [],
    "Total War": [],
    "Kingdom Hearts": [],
    "Counter-Strike": ["csgo", "cs2"],
    "Naruto": [],
    "NBA Live": [],
    "Batman": [],
    "Football Manager": ["fm"],
    "Brain Age": [],
    "Horizon": [],
    "Devil May Cry": ["dmc"],
    "Saints Row": [],
    "Gundam": [],
    "Splatoon": [],
    "Tales": [],
    "The Last of Us": [],
    "Tony Hawk's": ["tony hawk"],
    "Command & Conquer": ["command and conquer"],
    "James Bond": ["goldeneye"],
    "The Walking Dead": [],
    "Nintendogs": [],
    "Like a Dragon": ["yakuza"],
    "Half-Life": ["half life"],
    "Ratchet & Clank": ["ratchet and clank"],
    "Rayman": [],
    "Power Pros": [],
    "Dying Light": [],
    "Tiger Woods PGA Tour": ["pga", "tiger woods"],
    "Age of Empires": [],
    "Mystery Dungeon": [],
    "Petz": [],
    "Yu-Gi-Oh!": ["yu-gi-oh". "yugioh"],
    "Metroid": [],
    "Microsoft Flight Simulator": [],
    "Dynasty Warriors": [],
    "Imagine": [],
    "Super Robot Wars": [],
    "Prince of Persia": [],
    "Castlevania": [],
    "Frogger": [],
    "J.B. Harold": [],
    "Lemmings": [],
    "Simple": [],
    "SingStar": [],
    "SpongeBob SquarePants": ["spongebob", "squarepants"],
    "Spyro": [],
    "Mass Effect": [],
    "SimCity": [],
    "Watch Dogs": [],
    "Ace Combat": [],
    "Fire Emblem": [],
}


def scrape(page) -> list[dict]:
    """Scrape best-selling franchises from Wikipedia."""
    print("Loading Wikipedia franchises page...")
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(3)

    franchises = []
    seen = set()

    # Find all wikitable tables on the page
    tables = page.query_selector_all("table.wikitable")
    print(f"  Found {len(tables)} tables")

    for table_idx, table in enumerate(tables):
        print(f"  Processing table {table_idx + 1}...")
        rows = table.query_selector_all("tbody tr")

        for row in rows:
            if len(franchises) >= MAX_FRANCHISES:
                break

            try:
                cells = row.query_selector_all("td, th")

                # Skip rows with only 1 cell (description rows)
                if len(cells) != 3:
                    continue

                # Skip header row (contains "Franchise name", "Original release date", etc.)
                first_cell_text = cells[0].inner_text().strip()
                if first_cell_text == "Franchise name":
                    continue

                # Extract franchise name from first cell
                name_el = cells[0].query_selector("a") or cells[0]
                franchise = name_el.inner_text().strip()

                # Clean up name (remove citations like [a], [1], etc.)
                franchise = re.sub(r"\[.*?\]", "", franchise).strip()

                if not franchise or franchise in seen:
                    continue

                seen.add(franchise)
                rank = len(franchises) + 1

                # Get patterns for this franchise
                patterns = FRANCHISE_PATTERNS.get(franchise, [])
                # Always add the franchise name itself
                patterns_set = set(patterns)
                patterns_set.add(franchise.lower())
                patterns = sorted(list(patterns_set))

                franchises.append({
                    "franchise": franchise,
                    "rank": rank,
                    "patterns": patterns,
                })
                print(f"  [{rank}] {franchise} -> {patterns}")

            except Exception as e:
                continue

        if len(franchises) >= MAX_FRANCHISES:
            break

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
