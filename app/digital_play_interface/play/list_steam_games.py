#!/usr/bin/env python3
"""Extract all Steam games from Steam directories."""

import json
import os
import re
import sys
from pathlib import Path


def _find_steam_path() -> Path | None:
    """Find the Steam installation directory."""
    for path in [
        Path.home() / ".local/share/Steam",
        Path.home() / "local/app/Steam/.local/share/Steam",
    ]:
        if (path / "steamapps" / "libraryfolders.vdf").exists():
            return path
    return None


def _discover_library_folders(steam_path: Path) -> list[Path]:
    """Parse libraryfolders.vdf to find all Steam library steamapps dirs."""
    vdf_path = steam_path / "steamapps" / "libraryfolders.vdf"
    if not vdf_path.exists():
        return []
    try:
        content = vdf_path.read_text()
    except OSError:
        return []
    folders = []
    for match in re.finditer(r'"path"\s+"(.+?)"', content):
        steamapps = Path(match.group(1)) / "steamapps"
        if steamapps.is_dir():
            folders.append(steamapps)
    return folders


def scan_steam_manifests() -> dict[str, dict]:
    """Scan all Steam appmanifest files and extract games."""
    steam_path = _find_steam_path()
    if not steam_path:
        return {}

    games = {}
    for steamapps in _discover_library_folders(steam_path):
        try:
            entries = os.listdir(steamapps)
        except OSError:
            continue

        for filename in entries:
            if not (filename.startswith("appmanifest_") and filename.endswith(".acf")):
                continue

            manifest_path = os.path.join(steamapps, filename)
            try:
                with open(manifest_path) as f:
                    content = f.read()

                name_match = re.search(r'"name"\s+"(.+?)"', content)
                appid_match = re.search(r'"appid"\s+"(\d+)"', content)
                stateflags_match = re.search(r'"StateFlags"\s+"(\d+)"', content)

                if name_match and appid_match:
                    appid = appid_match.group(1)
                    name = name_match.group(1)
                    stateflags = int(stateflags_match.group(1)) if stateflags_match else 4
                    is_installed = bool(stateflags & 4)

                    games[name] = {
                        "appid": appid,
                        "installed": is_installed,
                        "stateflags": stateflags,
                        "library": str(steamapps),
                    }
            except Exception as e:
                print(f"Warning: Error reading {filename}: {e}", file=sys.stderr)

    return games

def main() -> None:
    from paths import STEAM_GAMES_LIST
    output_file = STEAM_GAMES_LIST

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
