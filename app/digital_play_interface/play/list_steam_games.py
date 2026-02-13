#!/usr/bin/env python3
"""Extract all Steam games from Steam directories."""

import json
import os
import re
from pathlib import Path

STORAGE_BASE = "/home/maximilienleclei/local/storage"

def scan_steam_manifests():
    """Scan all Steam appmanifest files and extract games."""
    games = {}

    # Check all possible storage drives
    for drive in ['g', 'h', 'i', 'j', 'k', 'l', 'm']:
        steamapps = os.path.join(STORAGE_BASE, drive, 'play/steam/steamapps')

        if not os.path.isdir(steamapps):
            continue

        # Scan appmanifest files
        for filename in os.listdir(steamapps):
            if not (filename.startswith("appmanifest_") and filename.endswith(".acf")):
                continue

            manifest_path = os.path.join(steamapps, filename)
            try:
                with open(manifest_path) as f:
                    content = f.read()

                # Extract game name
                name_match = re.search(r'"name"\s+"(.+?)"', content)
                # Extract app ID
                appid_match = re.search(r'"appid"\s+"(\d+)"', content)
                # Extract StateFlags to determine installation status
                stateflags_match = re.search(r'"StateFlags"\s+"(\d+)"', content)

                if name_match and appid_match:
                    appid = appid_match.group(1)
                    name = name_match.group(1)
                    stateflags = int(stateflags_match.group(1)) if stateflags_match else 4

                    # StateFlags: 4 = installed, others = not installed
                    is_installed = bool(stateflags & 4)

                    games[name] = {
                        "appid": appid,
                        "installed": is_installed,
                        "stateflags": stateflags
                    }
            except Exception as e:
                print(f"Warning: Error reading {filename}: {e}", file=__import__('sys').stderr)

    return games

def main():
    output_file = Path(__file__).parent / "steam_games.json"

    print("Scanning Steam directories...\n")
    games = scan_steam_manifests()

    if not games:
        print("Error: No Steam games found")
        return

    # Separate installed and non-installed
    installed = {k: v for k, v in games.items() if v['installed']}
    not_installed = {k: v for k, v in games.items() if not v['installed']}

    # Sort by name
    sorted_installed = sorted(installed.items())
    sorted_not_installed = sorted(not_installed.items())

    # Create JSON output
    games_list = [
        {
            "appid": data["appid"],
            "name": name,
            "installed": data["installed"]
        }
        for name, data in sorted(games.items(), key=lambda x: x[0])
    ]

    # Save to JSON
    with open(output_file, 'w') as f:
        json.dump(games_list, f, indent=2)

    print(f"✓ Saved {len(games_list)} games to {output_file.name}\n")

    # Print installed games
    print(f"INSTALLED ({len(installed)}):")
    for name, data in sorted_installed:
        print(f"  {data['appid']:<10} {name}")

    # Print non-installed games
    if not_installed:
        print(f"\nNOT INSTALLED ({len(not_installed)}):")
        for name, data in sorted_not_installed:
            print(f"  {data['appid']:<10} {name}")

    print(f"\nTotal: {len(games_list)} games ({len(installed)} installed, {len(not_installed)} not installed)")

if __name__ == "__main__":
    main()
