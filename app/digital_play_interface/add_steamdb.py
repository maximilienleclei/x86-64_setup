#!/usr/bin/env python3
"""Add SteamDB data to the existing spreadsheet."""

import json
from pathlib import Path

# Load existing scraped data
json_path = Path(__file__).parent / "scraped_data.json"
with open(json_path) as f:
    data = json.load(f)

# Load SteamDB games from text file
steamdb_file = Path(__file__).parent / "steamdb_games.txt"
steamdb_games = []
with open(steamdb_file) as f:
    for i, line in enumerate(f, 1):
        title = line.strip()
        if title:
            steamdb_games.append({
                "rank": i,
                "title": title,
                "rating": ""  # Rating not extracted
            })

data["steamdb"] = steamdb_games
print(f"Added {len(steamdb_games)} SteamDB games")

# Save updated data
with open(json_path, "w") as f:
    json.dump(data, f, indent=2)

print(f"Updated {json_path}")
print("\nNow run scrape_games.py with --spreadsheet-only to regenerate the spreadsheet")
