"""Scrape Wikipedia best-selling video game franchises.

Outputs individual games from franchises by looking up games in
additional_collections.json that are tagged with franchise names.

Output format:
    [{"title": str, "curr_rank": int, "prev_rank": int}, ...]
"""

import json
import re
import time
from pathlib import Path

URL = "https://en.wikipedia.org/w/index.php?title=List_of_best-selling_video_game_franchises&oldid=1272755120"
MAX_FRANCHISES = 200

OUTPUT_FILE = Path(__file__).with_suffix(".json")

# Mapping of franchise names to games (extracted from additional_collections.json)
# Ordered by Wikipedia franchise sales rank
FRANCHISE_GAMES = {
    "Mario": [
        "Donkey Kong",
        "Donkey Kong Jr.",
        "Super Mario Bros.",
        #"Super Mario Bros.: The Lost Levels",
        #"Super Mario Bros. 2",
        "Super Mario Bros. 3",
        "Super Mario All-Stars",
        "Super Mario World",
        #"Super Mario Kart",
        "Donkey Kong Country",
        "Donkey Kong Country 2: Diddy's Kong Quest",
        "Super Mario World 2: Yoshi's Island",
        "Donkey Kong Country 3: Dixie Kong's Double Trouble!",
        "Super Mario 64",
        #"Mario Kart 64",
        "Super Mario RPG: Legend of the Seven Stars",
        #"Mario Party",
        #"Mario Party 2",
        "Paper Mario",
        "Luigi's Mansion",
        "Super Mario Sunshine",
        #"Mario Kart: Double Dash!!",
        #"Mario & Luigi: Superstar Saga",
        "Paper Mario: The Thousand-Year Door",
        #"Mario Party 6",
        "Mario Kart DS",
        "New Super Mario Bros.",
        #"Super Paper Mario",
        "Super Mario Galaxy",
        "Mario Kart Wii",
        "New Super Mario Bros. Wii",
        "Mario & Luigi: Bowser's Inside Story",
        "Super Mario Galaxy 2",
        "Donkey Kong Country Returns",
        "Super Mario 3D Land",
        "Mario Kart 7",
        #"New Super Mario Bros. 2",
        #"New Super Mario Bros. U",
        "Luigi's Mansion: Dark Moon",
        #"Super Mario 3D World",
        "Mario Kart 8",
        "Captain Toad: Treasure Tracker",
        "Donkey Kong Country: Tropical Freeze",
        #"Super Mario Maker",
        #"Paper Mario: Color Splash",
        "Super Mario Odyssey",
        #"Mario + Rabbids Kingdom Battle",
        "Luigi's Mansion 3",
        #"Super Mario Maker 2",
        #"Paper Mario: The Origami King",
        #"Mario Kart Live: Home Circuit",
        "Super Mario 3D World + Bowser's Fury",
        #"Mario Party Superstars",
        #"Mario Strikers: Battle League",
        #"Mario + Rabbids Sparks of Hope",
        "Super Mario Bros. Wonder",
        #"Super Mario RPG",
        "Princess Peach: Showtime!",
        "Paper Mario: The Thousand-Year Door",
        "Luigi's Mansion 2 HD",
        #"Mario & Luigi: Brothership",
    ],
    "Tetris": [
        "Tetris (Game Boy)",
        "Tetris Effect: Connected",
    ],
    "Call of Duty": [
        "Call of Duty",
        #"Call of Duty 2",
        #"Call of Duty 3",
        "Call of Duty 4: Modern Warfare",
        #"Call of Duty: World at War",
        "Call of Duty: Modern Warfare 2",
        "Call of Duty: Black Ops",
        "Call of Duty: Modern Warfare 3",
        #"Call of Duty: Black Ops II",
        #"Call of Duty: Ghosts",
        #"Call of Duty: Advanced Warfare",
        #"Call of Duty: Black Ops III",
        #"Call of Duty: Infinite Warfare",
        "Call of Duty: WWII",
        #"Call of Duty: Black Ops 4",
        "Call of Duty: Modern Warfare",
        "Call of Duty: Black Ops Cold War",
        #"Call of Duty: Vanguard",
        #"Call of Duty: Modern Warfare II",
        #"Call of Duty: Modern Warfare III",
        "Call of Duty: Black Ops 6",
        #"Call of Duty: Black Ops 7",
    ],
    "Pokémon": [
        "Pokémon Red / Blue",
        "Pokémon Gold / Silver",
        "Pokémon Ruby / Sapphire",
        "Pokémon FireRed Version",
        "Pokémon Diamond / Pearl",
        "Pokémon Mystery Dungeon: Explorers of Sky",
        "Pokémon SoulSilver Version",
        "Pokémon Black / White",
        "Pokémon Black 2 / White 2",
        "Pokémon X / Y",
        "Pokémon Sun / Moon",
        "Pokémon Go",
        "Pokémon Sword / Shield",
        #"Pokémon Mystery Dungeon: Rescue Team DX",
        "Pokémon Legends: Arceus",
        "Pokémon Scarlet / Violet",
        #"Pokémon Legends: Z-A",
    ],
    "Grand Theft Auto": [
        #"Grand Theft Auto",
        #"Grand Theft Auto 2",
        #"Grand Theft Auto III",
        "Grand Theft Auto: Vice City",
        "Grand Theft Auto: San Andreas",
        "Grand Theft Auto IV",
        "Grand Theft Auto V",
    ],
    "Minecraft": [
        "Minecraft",
    ],
    "FIFA": [
        "EA SPORTS FC 25",
    ],
    "Wii": [
        "Wii Fit",
        "Wii Play",
        "Wii Sports",
        "Wii Sports Resort",
    ],
    "Lego": [
        "LEGO Batman: The Videogame",
        "LEGO MARVEL Super Heroes",
        "LEGO Star Wars: The Complete Saga",
    ],
    "The Sims": [
        "The Sims",
        "The Sims 4",
    ],
    "Assassin's Creed": [
        "Assassin's Creed",
        #"Assassin's Creed II",
        "Assassin's Creed: Brotherhood",
        "Assassin's Creed Revelations",
        "Assassin's Creed III",
        #"Assassin's Creed IV: Black Flag",
        #"Assassin's Creed Rogue",
        "Assassin's Creed Unity",
        #"Assassin's Creed Syndicate",
        "Assassin's Creed Origins",
        "Assassin's Creed Odyssey",
        #"Assassin's Creed Valhalla",
        #"Assassin's Creed Mirage",
        #"Assassin's Creed Shadows",
    ],
    "Final Fantasy": [
        #"Final Fantasy",
        #"Final Fantasy II",
        "Final Fantasy III",
        #"Final Fantasy IV",
        #"Final Fantasy V",
        #"Final Fantasy VI",
        "Final Fantasy Tactics",
        "Final Fantasy VII",
        #"Final Fantasy VIII",
        "Final Fantasy IX",
        "Final Fantasy X",
        #"Final Fantasy XI",
        #"Final Fantasy X-2",
        #"Final Fantasy Tactics Advance",
        #"Final Fantasy XII",
        #"Final Fantasy Tactics Advance 2",
        #"Final Fantasy XIII",
        "Final Fantasy XIV Online",
        #"Final Fantasy XIII-2",
        #"Lightning Returns: Final Fantasy XIII",
        "Final Fantasy XV",
        #"Final Fantasy XVI",
    ],
    "The Legend of Zelda": [
        #"The Legend of Zelda",
        #"Zelda II: The Adventure of Link",
        "The Legend of Zelda: A Link to the Past",
        "The Legend of Zelda: Link's Awakening",
        "The Legend of Zelda: Ocarina of Time",
        "The Legend of Zelda: Majora's Mask",
        #"The Legend of Zelda: Oracle of Seasons",
        #"The Legend of Zelda: Oracle of Ages",
        #"The Legend of Zelda: Four Swords",
        "The Legend of Zelda: The Wind Waker",
        #"The Legend of Zelda: Four Swords Adventures",
        #"The Legend of Zelda: The Minish Cap",
        "The Legend of Zelda: Twilight Princess",
        #"The Legend of Zelda: Phantom Hourglass",
        #"The Legend of Zelda: Spirit Tracks",
        #"The Legend of Zelda: Skyward Sword",
        "The Legend of Zelda: A Link Between Worlds",
        #"The Legend of Zelda: Tri Force Heroes",
        "The Legend of Zelda: Breath of the Wild",
        "The Legend of Zelda: Tears of the Kingdom",
        #"The Legend of Zelda: Echoes of Wisdom",
    ],
    "Resident Evil": [
        "Resident Evil",
        "Resident Evil 2",
        #"Resident Evil 3: Nemesis",
        #"Resident Evil: Code Veronica",
        #"Resident Evil 0",
        "Resident Evil 4",
        "Resident Evil 5",
        #"Resident Evil 6",
        "Resident Evil 7: Biohazard",
        "Resident Evil Village",
        #"Resident Evil 4 Remake",
    ],
    "Sonic the Hedgehog": [
        "Sonic the Hedgehog",
        #"Sonic the Hedgehog 2",
        #"Sonic CD",
        "Sonic the Hedgehog 3",
        #"Sonic & Knuckles",
        #"Sonic Adventure",
        #"Sonic Adventure 2",
        #"Sonic Heroes",
        #"Shadow the Hedgehog",
        #"Sonic the Hedgehog (2006)",
        #"Sonic Unleashed",
        #"Sonic Colors",
        #"Sonic Generations",
        #"Sonic Lost World",
        #"Sonic Boom: Rise of Lyric",
        "Sonic Mania",
        #"Sonic Forces",
        #"Sonic Frontiers",
        #"Sonic Superstars",
        "The Murder of Sonic the Hedgehog",
        #"Sonic X Shadow Generations",
    ],
    "Need for Speed": [
        #"The Need for Speed",
        #"Need for Speed II",
        #"Need for Speed III: Hot Pursuit",
        #"Need for Speed: High Stakes",
        #"Need for Speed: Porsche Unleashed",
        "Need for Speed: Hot Pursuit 2",
        "Need for Speed: Underground",
        "Need for Speed: Underground 2",
        "Need for Speed: Most Wanted",
        "Need for Speed: Carbon",
        "Need for Speed: ProStreet",
        #"Need for Speed: Undercover",
        #"Need for Speed: Shift",
        #"Need for Speed: Nitro",
        #"Need for Speed: World",
        #"Need for Speed: Hot Pursuit",
        #"Shift 2: Unleashed",
        #"Need for Speed: The Run",
        #"Need for Speed: Most Wanted",
        #"Need for Speed Rivals",
        #"Need for Speed: No Limits",
        #"Need for Speed",
        #"Need for Speed Payback",
        "Need for Speed Heat",
        #"Need for Speed Unbound",
    ],
    "NBA 2K": [
        "NBA 2K 25",
    ],
    "Star Wars": [
        "Star Wars Jedi: Fallen Order",
        "Star Wars: Battlefront II (2005)",
        "Star Wars: Empire at War",
        "Star Wars: Knight of the Old Republic",
        "Star Wars: Knight of the Old Republic II - The Sith Lords",
        "Star Wars: The Old Republic",
        "LEGO Star Wars: The Complete Saga",
        "Star Wars: Battlefront II (2017)",
    ],
    "Madden NFL": [
        "Madden NFL 08",
    ],
    "Monster Hunter": [
        "Monster Hunter: World",
        "Monster Hunter Rise",
        "Monster Hunter Wilds",
    ],
    "eFootball": [
        "eFootball",
    ],
    "Tomb Raider": [
        "Tomb Raider",
        "Rise of the Tomb Raider",
        "Shadow of the Tomb Raider",
    ],
    "WWE 2K": [
        "WWE 2K Battlegrounds",
    ],
    "Red Dead": [
        "Red Dead Redemption",
        "Red Dead Redemption 2",
    ],
    "Wizarding World": [
        "Hogwarts Legacy",
    ],
    "Gran Turismo": [
        "Gran Turismo 4",
    ],
    "Battlefield": [
        #"Battlefield 1942",
        #"Battlefield Vietnam",
        #"Battlefield 2",
        #"Battlefield 2142",
        #"Battlefield: Bad Company",
        #"Battlefield 1943",
        #"Battlefield: Bad Company 2",
        #"Battlefield 3",
        #"Battlefield 4",
        #"Battlefield Hardline",
        "Battlefield 1",
        "Battlefield V",
        "Battlefield 2042",
        "Battlefield 6",
    ],
    "Dragon Quest": [
        "Dragon Quest VIII: Journey of the Cursed King",
        "Dragon Quest XI: Echoes of an Elusive Age",
    ],
    "Borderlands": [
        "Borderlands",
        "Borderlands 2",
        "Borderlands: The Pre-Sequel",
        "Borderlands 3",
        "Borderlands 4",
    ],
    "Mortal Kombat": [
        "Mortal Kombat 11",
    ],
    "Tom Clancy's": [
        "Tom Clancy's Rainbow Six Siege X",
    ],
    "Halo": [
        "Halo: The Master Chief Collection",
        "Halo Infinite",
    ],
    "Just Dance": [
        "Just Dance 2024",
    ],
    "Animal Crossing": [
        "Animal Crossing: New Horizons",
    ],
    "Super Smash Bros.": [
        "Super Smash Bros. Brawl",
        "Super Smash Bros. Melee",
        "Super Smash Bros. Ultimate",
    ],
    "The Witcher": [
        "The Witcher",
        "The Witcher 2: Assassins of Kings",
        "The Witcher 3: Wild Hunt",
    ],
    "Dragon Ball": [
        "DRAGON BALL FighterZ",
        "Dragon Ball Z: Budokai Tenkaichi 3",
        "DRAGON BALL: Sparking! ZERO",
    ],
    "Worms": [
        "Worms Armageddon",
        "Worms WMD",
    ],
    "Crash Bandicoot": [
        "Crash Bandicoot N. Sane Trilogy",
        "Crash Bandicoot 4: It's About Time",
    ],
    "Civilization": [
        "Sid Meier's Civilization V",
        "Sid Meier's Civilization VI",
    ],
    "God of War": [
        "God of War (2005)",
        "God of War II",
        "God of War III",
        "God of War (2018)",
        "God of War Ragnarök",
    ],
    "The Oregon Trail": [
        "The Oregon Trail",
    ],
    "Pac-Man": [
        "Pac-Man",
    ],
    "Metal Gear": [
        #"Metal Gear",
        #"Metal Gear 2: Solid Snake",
        "Metal Gear Solid",
        "Metal Gear Solid 2: Sons of Liberty",
        "Metal Gear Solid 3: Snake Eater",
        #"Metal Gear Solid: Portable Ops",
        #"Metal Gear Solid 4: Guns of the Patriots",
        #"Metal Gear Solid: Peace Walker",
        "Metal Gear Rising: Revengeance",
        #"Metal Gear Solid V: Ground Zeroes",
        "Metal Gear Solid V: The Phantom Pain",
    ],
    "The Elder Scrolls": [
        #"The Elder Scrolls: Arena",
        #"The Elder Scrolls II: Daggerfall",
        "The Elder Scrolls III: Morrowind",
        "The Elder Scrolls IV: Oblivion",
        "The Elder Scrolls V: Skyrim",
        "The Elder Scrolls Online",
    ],
    "Spider-Man": [
        "Marvel's Spider-Man",
        "Marvel's Spider-Man: Miles Morales",
        "Marvel's Spider-Man 2",
    ],
    "Tekken": [
        "Tekken 8",
    ],
    "Street Fighter": [
        "Street Fighter 6",
    ],
    "Bejeweled": [
        "Bejeweled 3",
    ],
    "Far Cry": [
        "Far Cry 3",
        "Far Cry 4",
        "Far Cry 5",
    ],
    "Diablo": [
        #"Diablo",
        "Diablo II",
        #"Diablo III",
        #"Diablo IV",
    ],
    "Destiny": [
        "Destiny 2",
    ],
    "Kirby": [
        "Kirby: Planet Robobot",
        "Kirby Air Riders",
    ],
    "Uncharted": [
        "Uncharted: The Nathan Drake Collection",
        "Uncharted 4: A Thief's End",
    ],
    "BioShock": [
        "BioShock",
        "BioShock 2",
        "BioShock Infinite",
    ],
    "Megami Tensei": [
        "Shin Megami Tensei: Digital Devil Saga 2",
        "Shin Megami Tensei: Strange Journey",
        "Shin Megami Tensei IV",
        "Persona 2: Eternal Punishment",
        "Persona 3",
        "Persona 4",
        "Persona 5",
    ],
    "Mega Man": [
        "Mega Man X",
        "Mega Man X4",
        "Mega Man Zero 3",
        "Mega Man 11",
    ],
    "Guitar Hero": [
        "Guitar Hero III: Legends of Rock",
    ],
    "Gears of War": [
        "Gears of War",
    ],
    "Medal of Honor": [
        "Medal of Honor",
    ],
    "Fallout": [
        #"Fallout",
        "Fallout 2",
        #"Fallout Tactics",
        "Fallout 3",
        "Fallout: New Vegas",
        "Fallout Shelter",
        "Fallout 4",
        "Fallout 76",
    ],
    "Dark Souls": [
        "Dark Souls III",
    ],
    "Total War": [
        "Total War: Warhammer",
        "Total War: Warhammer II",
        "Total War: Three Kingdoms",
        "Total War: Warhammer III",
    ],
    "Kingdom Hearts": [
        "Kingdom Hearts",
        "Kingdom Hearts II",
        #"Kingdom Hearts III",
    ],
    "Counter-Strike": [
        "Counter-Strike",
        "Counter-Strike: Source",
        "Counter-Strike: Global Offensive",
        "Counter-Strike 2",
    ],
    "Naruto": [
        "NARUTO SHIPPUDEN: Ultimate Ninja STORM 4",
    ],
    "NBA Live": [
        "NBA Live 19",
    ],
    "Batman": [
        "LEGO Batman: The Videogame",
        "Batman: Arkham Asylum",
        "Batman: Arkham City",
        "Batman: Arkham Origins",
        "Batman: Arkham Knight",
    ],
    "Football Manager": [
        "Football Manager 2024",
    ],
    "Brain Age": [
        "Brain Age",
    ],
    "Horizon": [
        "Horizon Zero Dawn",
    ],
    "Devil May Cry": [
        "Devil May Cry 3",
        "Devil May Cry 5",
    ],
    "Saints Row": [
        "Saints Row: The Third",
    ],
    "Gundam": [
        "Gundam Breaker 4",
    ],
    "Splatoon": [
        "Splatoon 3",
    ],
    "Tales": [
        "Tales of Vesperia",
    ],
    "The Last of Us": [
        "The Last of Us Part I",
        "The Last of Us Part II",
    ],
    "Tony Hawk's": [
        "Tony Hawk's Pro Skater 1 + 2",
    ],
    "Command & Conquer": [
        "Command & Conquer: Red Alert 2",
    ],
    "James Bond": [
        "GoldenEye 007",
    ],
    "The Walking Dead": [
        "The Walking Dead: The Telltale Definitive Series",
    ],
    "Nintendogs": [
        "Nintendogs + Cats",
    ],
    "Like a Dragon": [
        "Yakuza 0",
    ],
    "Half-Life": [
        "Half-Life",
        "Half-Life 2",
        "Half-Life: Alyx",
    ],
    "Ratchet & Clank": [
        "Ratchet & Clank: Up Your Arsenal",
        "Ratchet & Clank: Rift Apart",
    ],
    "Rayman": [
        "Rayman Legends",
    ],
    "Power Pros": [
        "eBaseball Powerful Pro Yakyuu 2024",
    ],
    "Dying Light": [
        "Dying Light",
        "Dying Light 2: Stay Human",
    ],
    "Tiger Woods PGA Tour": [
        "PGA Tour 2k23",
    ],
    "Age of Empires": [
        "Age of Empires II",
    ],
    "Mystery Dungeon": [
        "Shiren the Wanderer: The Mystery Dungeon of Serpentcoil Island",
    ],
    "Petz": [
        "Petz Dogz 2",
    ],
    "Yu-Gi-Oh!": [
        "Yu-Gi-Oh! Duel Links",
        "Yu-Gi-Oh! Master Duel",
    ],
    "Metroid": [
        "Metroid Dread",
    ],
    "Microsoft Flight Simulator": [
        "Microsoft Flight Simulator (2020)",
    ],
    "Dynasty Warriors": [
        "DYNASTY WARRIORS: ORIGIN",
    ],
    "Imagine": [
        "Imagine: Party Babyz",
    ],
    "Super Robot Wars": [
        "Super Robot Wars 30",
    ],
    "Prince of Persia": [
        "Prince of Persia: The Sands of Time",
    ],
    "Castlevania": [
        "Castlevania: Symphony of the Night",
    ],
    "Frogger": [
        "Frogger",
    ],
    "J.B. Harold": [
        "J.B. Harold Murder Club",
    ],
    "Lemmings": [
        "Lemmings",
    ],
    "Simple": [
        "Simple 1500 Series",
    ],
    "SingStar": [
        "SingStar",
    ],
    "SpongeBob SquarePants": [
        "SpongeBob SquarePants: Battle for Bikini Bottom - Rehydrated",
    ],
    "Spyro": [
        "Spyro Reignited Trilogy",
    ],
    "Mass Effect": [
        "Mass Effect Legendary Edition",
    ],
    "SimCity": [
        "SimCity 4",
    ],
    "Watch Dogs": [
        "Watch Dogs",
        "Watch Dogs 2",
    ],
    "Ace Combat": [
        "Ace Combat 7: Skies Unknown",
    ],
    "Fire Emblem": [
        "Fire Emblem: Three Houses",
    ],
}


def scrape(page) -> list[dict]:
    """Scrape best-selling franchises from Wikipedia.

    Returns list of games (not franchises) with their franchise rank.
    """
    print("Loading Wikipedia franchises page...")
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(3)

    games = []
    seen_games = set()
    franchises_processed = 0

    # Find all wikitable tables on the page
    tables = page.query_selector_all("table.wikitable")
    print(f"  Found {len(tables)} tables")

    for table_idx, table in enumerate(tables):
        print(f"  Processing table {table_idx + 1}...")
        rows = table.query_selector_all("tbody tr")

        for row in rows:
            if franchises_processed >= MAX_FRANCHISES:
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

                if not franchise:
                    continue

                franchises_processed += 1
                franchise_rank = franchises_processed

                # Find all games for this franchise
                franchise_titles = FRANCHISE_GAMES.get(franchise, [])

                if franchise_titles:
                    print(f"  [{franchise_rank}] {franchise} -> {len(franchise_titles)} games")
                    for title in franchise_titles:
                        # Avoid duplicates (a game might be in multiple franchises)
                        if title not in seen_games:
                            seen_games.add(title)
                            games.append({"title": title, "rank": franchise_rank})
                else:
                    print(f"  [{franchise_rank}] {franchise} -> no games in mapping")

            except Exception as e:
                continue

        if franchises_processed >= MAX_FRANCHISES:
            break

    print(f"Final: {len(games)} games from {franchises_processed} franchises")
    return games


def save(games: list[dict]):
    """Save games using shared utility (with curr/prev rank tracking)."""
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from utils import save_games
    save_games(games, OUTPUT_FILE, min_games=10)


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.firefox.launch(headless=True)
        page = browser.new_page()
        games = scrape(page)
        save(games)
        browser.close()
