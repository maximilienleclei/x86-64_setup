"""Scrape Wikipedia best-selling video game franchises.

Outputs individual games from franchises by looking up games in
additional_collections.json that are tagged with franchise names.

Output format:
    [{"title": str, "curr_rank": int, "prev_rank": int}, ...]
"""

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
        "Mario Bros.",
        "Donkey Kong 3",
        "Super Mario Bros.: The Lost Levels",
        "Super Mario Bros. 2",
        "Super Mario Land",
        "Dr. Mario",
        "Super Mario Kart",
        "Super Mario Land 2: 6 Golden Coins",
        "Wario Land: Super Mario Land 3",
        "Mario Kart 64",
        "Diddy Kong Racing",
        "Mario Party",
        "Donkey Kong 64",
        "Mario Party 2",
        "Mario Party 3",
        "Mario Kart: Super Circuit",
        "Mario Party 4",
        "Mario Kart: Double Dash!!",
        "Mario Party 6",
        "Mario Party Advance",
        "Mario Party 7",
        "Mario Party 5",
        "Mario Party 8",
        "Mario Party DS",
        "Mario & Sonic at the Olympic Games",
        "Mario & Sonic at the Olympic Winter Games",
        "Mario Party 9",
        "New Super Mario Bros. 2",
        "New Super Mario Bros. U + New Super Luigi U",
        "Super Mario 3D World",
        "Mario Party 10",
        "Super Mario Maker",
        "Mario Party: Star Rush",
        "Mario Party: The Top 100",
        "Mario Kart 8 Deluxe",
        "Mario Tennis Aces",
        "Super Mario Party",
        "Super Mario Maker 2",
        "Mario Party Superstars",
        "Super Mario Party Jamboree",
        "Mario Kart World",
        "Donkey Kong Bananza",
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
        "Call of Duty 2",
        "Call of Duty 3",
        "Call of Duty: World at War",
        "Call of Duty: Black Ops II",
        "Call of Duty: Ghosts",
        "Call of Duty: Advanced Warfare",
        "Call of Duty: Black Ops III",
        "Call of Duty: Infinite Warfare",
        "Call of Duty: Black Ops 4",
        "Call of Duty: Vanguard",
        "Call of Duty: Modern Warfare II (2022)",
        "Call of Duty: Modern Warfare III (2023)",
        "Call of Duty: Black Ops 7",
        "Call of Duty: Modern Warfare 4",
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
        "Pokémon Legends: Z-A",
        "Pokémon Pokopia",
    ],
    "Grand Theft Auto": [
        #"Grand Theft Auto",
        #"Grand Theft Auto 2",
        #"Grand Theft Auto III",
        "Grand Theft Auto: Vice City",
        "Grand Theft Auto: San Andreas",
        "Grand Theft Auto IV",
        "Grand Theft Auto V",
        "Grand Theft Auto",
        "Grand Theft Auto 2",
        "Grand Theft Auto III",
    ],
    "Minecraft": [
        "Minecraft",
    ],
    "FIFA": [
        "EA SPORTS FC 25",
        "EA SPORTS FC 26",
    ],
    "Wii": [
        "Wii Fit",
        "Wii Play",
        "Wii Sports",
        "Wii Sports Resort",
        "Wii Sports + Wii Sports Resort",
    ],
    "Lego": [
        "LEGO Batman: The Videogame",
        "LEGO MARVEL Super Heroes",
        "LEGO Star Wars: The Complete Saga",
        "LEGO Batman: Legacy of the Dark Knight",
    ],
    "The Sims": [
        "The Sims",
        "The Sims 4",
        "The Sims 2",
        "The Sims 3",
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
        "Assassin's Creed II",
        "Assassin's Creed IV: Black Flag",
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
        "Final Fantasy",
        "Final Fantasy II",
        "Final Fantasy IV",
        "Final Fantasy V",
        "Final Fantasy VI",
        "Final Fantasy VIII",
        "FINAL FANTASY XI",
        "Final Fantasy X-2",
        "Final Fantasy XII",
        "Final Fantasy XIII",
        "Final Fantasy XIII-2",
        "Lightning Returns: Final Fantasy XIII",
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
        "The Legend of Zelda",
        "Zelda II: The Adventure of Link",
        "The Legend of Zelda: Oracle of Seasons",
        "The Legend of Zelda: Oracle of Ages",
        "The Legend of Zelda: Four Swords",
        "The Legend of Zelda: Four Swords Adventures",
        "The Legend of Zelda: The Minish Cap",
        "The Legend of Zelda: Phantom Hourglass",
        "The Legend of Zelda: Spirit Tracks",
        "The Legend of Zelda: Skyward Sword",
        "The Legend of Zelda: Tri Force Heroes",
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
        "Resident Evil 3: Nemesis",
        "Resident Evil Code: Veronica",
        "Resident Evil Zero",
        "Resident Evil 6",
        "Resident Evil Requiem",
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
        "Sonic the Hedgehog 2",
        "Sonic CD",
        "Sonic Chaos",
        "Sonic the Hedgehog 3 & Knuckles",
        "Sonic Triple Trouble",
        "Tails Adventure",
        "Sonic Blast",
        "Sonic Adventure",
        "Sonic Adventure 2",
        "Sonic Advance",
        "Sonic Advance 2",
        "Sonic Battle",
        "Sonic Heroes",
        "Sonic Advance 3",
        "Sonic Rush",
        "Shadow the Hedgehog",
        "Sonic the Hedgehog (2006)",
        "Sonic Rivals",
        "Sonic and the Secret Rings",
        "Sonic Rush Adventure",
        "Sonic Rivals 2",
        "Sonic Unleashed",
        "Sonic and the Black Knight",
        "Sonic & SEGA All-Stars Racing",
        "Sonic Colors",
        "Sonic Generations",
        "Sonic & All-Stars Racing Transformed",
        "Sonic Lost World",
        "Sonic Forces",
        "Sonic Frontiers",
        "Sonic Superstars",
        "Sonic X Shadow Generations",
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
        "Star Wars: The Old Republic",
        "LEGO Star Wars: The Complete Saga",
        "Star Wars: Battlefront II (2017)",
        "Star Wars",
        "STAR WARS Battlefront",
        "Star Wars: Knights of the Old Republic",
        "Star Wars: Knights of the Old Republic II - The Sith Lords",
    ],
    "Madden NFL": [
        "Madden NFL 08",
    ],
    "Monster Hunter": [
        "Monster Hunter: World",
        "Monster Hunter Rise",
        "Monster Hunter Wilds",
        "Monster Hunter Freedom",
        #"Monster Hunter 2",
        "Monster Hunter Freedom Unite",
        "Monster Hunter Portable 3rd",
        "Monster Hunter 3 Ultimate",
        "Monster Hunter 4 Ultimate",
        "Monster Hunter Generations Ultimate",
    ],
    "eFootball": [
        "eFootball",
    ],
    "Tomb Raider": [
        "Tomb Raider",
        "Rise of the Tomb Raider",
        "Shadow of the Tomb Raider",
        "Tomb Raider (1996)",
        "Tomb Raider II",
        "Tomb Raider III",
        "Tomb Raider: The Last Revelation",
        "Tomb Raider: Chronicles",
        "Tomb Raider: The Angel of Darkness",
        "Tomb Raider: Legend",
        "Tomb Raider: Anniversary",
        "Tomb Raider: Underworld",
    ],
    "WWE 2K": [
        "WWE 2K Battlegrounds",
        "WWE 2K26",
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
        "Battlefield 1942",
        "Battlefield Vietnam",
        "Battlefield 2",
        "Battlefield 2: Modern Combat",
        "Battlefield 2142",
        "Battlefield: Bad Company",
        "Battlefield 1943",
        "Battlefield Heroes",
        "Battlefield: Bad Company 2",
        "Battlefield 3",
        "Battlefield 4",
        "Battlefield Hardline",
    ],
    "Dragon Quest": [
        "Dragon Quest VIII: Journey of the Cursed King",
        "Dragon Quest XI: Echoes of an Elusive Age",
        "Dragon Quest",
        "Dragon Quest II: Luminaries of the Legendary Line",
        "Dragon Quest III: The Seeds of Salvation",
        "Dragon Quest IV: Chapters of the Chosen",
        "Dragon Quest V: Hand of the Heavenly Bride",
        "Dragon Quest VI: Realms of Revelation",
        "Dragon Quest VII: Fragments of the Forgotten Past",
        "Dragon Quest IX: Sentinels of the Starry Skies",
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
        "Mortal Kombat",
        "Mortal Kombat II",
        "Mortal Kombat 3",
        "Mortal Kombat 4",
        "Mortal Kombat: Deadly Alliance",
        "Mortal Kombat: Deception",
        "Mortal Kombat: Armageddon",
        "Mortal Kombat vs. DC Universe",
        "Mortal Kombat: Komplete Edition",
        "Mortal Kombat X",
        "Mortal Kombat 1",
    ],
    "Tom Clancy's": [
    ],
    "Halo": [
        "Halo: The Master Chief Collection",
        "Halo Infinite",
        "Tom Clancy's Splinter Cell: Chaos Theory",
        "Tom Clancy's Rainbow Six Siege",
        "Tom Clancy's The Division",
        "Tom Clancy's Ghost Recon Wildlands",
        "Halo: Combat Evolved",
        "Halo 2",
        "Halo 3",
        "Halo 3: ODST",
        "Halo: Reach",
        "Halo 4",
        "Halo 5: Guardians",
    ],
    "Just Dance": [
        "Just Dance 2024",
        "Just Dance 2014",
    ],
    "Animal Crossing": [
        "Animal Crossing: New Horizons",
        "Animal Crossing",
        "Animal Crossing: Wild World",
        "Animal Crossing: City Folk",
        "Animal Crossing: New Leaf",
    ],
    "Super Smash Bros.": [
        "Super Smash Bros. Brawl",
        "Super Smash Bros. Melee",
        "Super Smash Bros. Ultimate",
        "Super Smash Bros.",
        "Super Smash Bros. for Nintendo 3DS",
        "Super Smash Bros. for Wii U",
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
        "Crash Bandicoot",
        "Crash Bandicoot 2: Cortex Strikes Back",
        "Crash Bandicoot: Warped",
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
        "God of War: Ascension",
    ],
    "The Oregon Trail": [
        "The Oregon Trail",
    ],
    "Pac-Man": [
        "Pac-Man",
        "Ms. Pac-Man",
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
        "Metal Gear",
        "Metal Gear Solid 4: Guns of the Patriots",
        "Metal Gear Solid V: Ground Zeroes",
    ],
    "The Elder Scrolls": [
        #"The Elder Scrolls: Arena",
        #"The Elder Scrolls II: Daggerfall",
        "The Elder Scrolls III: Morrowind",
        "The Elder Scrolls IV: Oblivion",
        "The Elder Scrolls V: Skyrim",
        "The Elder Scrolls Online",
        "The Elder Scrolls: Arena",
        "The Elder Scrolls II: Daggerfall",
    ],
    "Spider-Man": [
        "Marvel's Spider-Man",
        "Marvel's Spider-Man: Miles Morales",
        "Marvel's Spider-Man 2",
    ],
    "Tekken": [
        "Tekken 8",
        "Tekken",
        "Tekken 2",
        "Tekken 3",
        "Tekken 4",
        "Tekken 5",
        "Tekken 5: Dark Resurrection",
        "Tekken 6",
        "Tekken 7",
    ],
    "Street Fighter": [
        "Street Fighter 6",
        "Street Fighter",
        "Super Street Fighter II Turbo",
        "Street Fighter Alpha",
        "Street Fighter Alpha 2",
        "Street Fighter Alpha 3",
        "Street Fighter III: 3rd Strike",
        "Ultra Street Fighter IV",
        "Street Fighter V",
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
        "Diablo",
        "Diablo III",
        "Diablo Immortal",
    ],
    "Destiny": [
        "Destiny 2",
    ],
    "Kirby": [
        "Kirby: Planet Robobot",
        "Kirby Air Riders",
        "Kirby Super Star Ultra",
        "Kirby and the Forgotten Land",
    ],
    "Uncharted": [
        "Uncharted: The Nathan Drake Collection",
        "Uncharted 4: A Thief's End",
        "Uncharted: Drake's Fortune",
        "Uncharted 2: Among Thieves",
        "Uncharted 3: Drake's Deception",
        "Uncharted: Legacy of Thieves Collection",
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
        "Revelations: Persona",
        "Persona 2: Innocent Sin",
        "Shin Megami Tensei: Digital Devil Saga",
    ],
    "Mega Man": [
        "Mega Man X",
        "Mega Man X4",
        "Mega Man Zero 3",
        "Mega Man 11",
        "Mega Man",
        "Mega Man 2",
        "Mega Man X2",
        "Mega Man X3",
        "Mega Man Zero",
        "Mega Man Zero 2",
        "Mega Man Zero 4",
    ],
    "Guitar Hero": [
        "Guitar Hero III: Legends of Rock",
    ],
    "Gears of War": [
        "Gears of War",
        "Gears of War 2",
        "Gears of War 3",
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
        "Fallout",
        "Fallout Tactics",
    ],
    "Dark Souls": [
        "Dark Souls III",
        "Dark Souls",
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
        "Kingdom Hearts Final Mix",
        "Kingdom Hearts: Chain of Memories",
        "Kingdom Hearts: 358-2 Days",
        "Kingdom Hearts: Birth by Sleep",
        "Kingdom Hearts 3D: Dream Drop Distance",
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
        "Horizon Zero Dawn Remastered",
        "Horizon Forbidden West",
    ],
    "Devil May Cry": [
        "Devil May Cry 3",
        "Devil May Cry 5",
        "Devil May Cry",
        "Devil May Cry 4",
    ],
    "Saints Row": [
        "Saints Row: The Third",
    ],
    "Gundam": [
        "Gundam Breaker 4",
        "Gundam Breaker 3",
    ],
    "Splatoon": [
        "Splatoon 3",
        "Splatoon",
        "Splatoon 2",
    ],
    "Tales": [
        "Tales of Vesperia",
        "Tales of the Abyss",
    ],
    "The Last of Us": [
        "The Last of Us Part I",
        "The Last of Us Part II",
    ],
    "Tony Hawk's": [
        "Tony Hawk's Pro Skater 1 + 2",
        "Tony Hawk's Pro Skater",
        "Tony Hawk's Pro Skater 2",
        "Tony Hawk's Pro Skater 3",
        "Tony Hawk's Pro Skater 4",
        "Tony Hawk's Underground",
        "Tony Hawk's Underground 2",
        "Tony Hawk's American Wasteland",
    ],
    "Command & Conquer": [
        "Command & Conquer",
        "Command & Conquer: Red Alert",
        "Command & Conquer: Tiberian Sun",
        "Command & Conquer: Red Alert 2",
        "Command & Conquer: Generals",
        "Command & Conquer: Generals – Zero Hour",
        "Command & Conquer 3: Tiberium Wars",
        "Command & Conquer 3: Kane's Wrath",
        "Command & Conquer: Red Alert 3",
    ],
    "James Bond": [
        "GoldenEye 007",
        "007 First Light",
    ],
    "The Walking Dead": [
        "The Walking Dead: The Telltale Definitive Series",
    ],
    "Nintendogs": [
        "Nintendogs + Cats",
        "Nintendogs: Best Friends",
    ],
    "Like a Dragon": [
        "Yakuza 0",
        "Yakuza",
        "Yakuza 2",
        "Yakuza 3",
        "Yakuza 4",
        "Yakuza 5",
        "Yakuza 6: The Song of Life",
        "Yakuza: Like a Dragon",
        "Like a Dragon: Infinite Wealth",
    ],
    "Half-Life": [
        "Half-Life",
        "Half-Life 2",
        "Half-Life: Alyx",
    ],
    "Ratchet & Clank": [
        "Ratchet & Clank: Up Your Arsenal",
        "Ratchet & Clank: Rift Apart",
        "Ratchet & Clank",
        "Ratchet & Clank: Going Commando",
        "Ratchet: Deadlocked",
        "Ratchet & Clank Future: Tools of Destruction",
        "Ratchet & Clank Future: A Crack in Time",
        "Ratchet & Clank: Into the Nexus",
    ],
    "Rayman": [
        "Rayman Legends",
        "Rayman",
        "Rayman 2: The Great Escape",
        "Rayman 3: Hoodlum Havoc",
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
        "Age of Empires",
        "Age of Empires III: Definitive Edition",
        "Age of Mythology",
        "Age of Empires IV",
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
        "Metroid",
        "Metroid II: Return of Samus",
        "Super Metroid",
        "Metroid Fusion",
        "Metroid Prime",
        "Metroid Prime 2: Echoes",
        "Metroid Prime 3: Corruption",
        "Metroid: Other M",
        "Metroid Prime 4: Beyond",
        "Metroid Ravenous",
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
        "Super Robot Wars V",
    ],
    "Prince of Persia": [
        "Prince of Persia: The Sands of Time",
        "Prince of Persia: The Lost Crown",
    ],
    "Castlevania": [
        "Castlevania: Symphony of the Night",
        "Akumajō Dracula",
        "Akumajō Dracula X: Chi no Rondo",
        "Castlevania: Aria of Sorrow",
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
        "SpongeBob SquarePants: Battle for Bikini Bottom",
    ],
    "Spyro": [
        "Spyro Reignited Trilogy",
        "Spyro the Dragon",
        "Spyro 2: Ripto's Rage!",
        "Spyro: Year of the Dragon",
    ],
    "Mass Effect": [
        "Mass Effect Legendary Edition",
        "Mass Effect",
        "Mass Effect 2",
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
        "Air Combat",
        "Ace Combat 2",
        "Ace Combat 3: Electrosphere",
        "Ace Combat 04: Shattered Skies",
        "Ace Combat 5: The Unsung War",
        "Ace Combat Zero: The Belkan War",
        "Ace Combat X: Skies of Deception",
        "Ace Combat 6: Fires of Liberation",
        "Ace Combat Xi: Skies of Incursion",
        "Ace Combat: Assault Horizon Legacy",
    ],
    "Fire Emblem": [
        "Fire Emblem: Three Houses",
        "Fire Emblem: Path of Radiance",
        "Fire Emblem: Radiant Dawn",
        "Fire Emblem Awakening",
        "Fire Emblem: Fortune's Weave",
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

            except Exception:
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
