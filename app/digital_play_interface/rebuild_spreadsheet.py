#!/usr/bin/env python3
"""Rebuild spreadsheet from existing JSON data."""

import json
from pathlib import Path

# Import create_spreadsheet from the main script
import sys
sys.path.insert(0, str(Path(__file__).parent))
from scrape_games import create_spreadsheet

# Load existing data
json_path = Path(__file__).parent / "scraped_data.json"
with open(json_path) as f:
    data = json.load(f)

# Print summary
print("=== Data Summary ===")
for source, games in data.items():
    print(f"{source}: {len(games)} games")

# Create spreadsheet
output_path = Path(__file__).parent / "video_games_database.xlsx"
create_spreadsheet(data, output_path)
