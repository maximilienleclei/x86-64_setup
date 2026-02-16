"""Shared utilities for scrapers."""

import json
import subprocess
from pathlib import Path


def save_games(
    games: list[dict],
    output_file: Path,
    min_games: int = 20,
    min_ratio: float = 0.5,
):
    """Save scraped games, merging with existing data.

    - curr_rank → prev_rank for existing games
    - Games that fell off get curr_rank = -1
    - New games get prev_rank = -1

    Safety: Refuses to save if games count is below min_games or
    drops below min_ratio of existing count (protects against silent failures).
    """
    # Load existing data
    existing = {}
    if output_file.exists():
        with open(output_file) as f:
            for game in json.load(f):
                existing[game["title"]] = game

    # Safety checks
    if len(games) < min_games:
        print(f"SKIPPED SAVE: Only {len(games)} games (minimum {min_games})")
        return
    if existing and len(games) < len(existing) * min_ratio:
        print(f"SKIPPED SAVE: {len(games)} games is less than {min_ratio*100:.0f}% of existing {len(existing)}")
        return

    new_titles = {g["title"] for g in games}
    result = []

    # Games that fell off
    for title, game in existing.items():
        if title not in new_titles:
            prev_rank = game.get("curr_rank", -1)
            result.append({"title": title, "curr_rank": -1, "prev_rank": prev_rank})

    # Current games
    for game in games:
        title = game["title"]
        curr_rank = game["rank"]
        prev_rank = existing.get(title, {}).get("curr_rank", curr_rank)
        result.append({"title": title, "curr_rank": curr_rank, "prev_rank": prev_rank})

    with open(output_file, "w") as f:
        json.dump(result, f, indent=2)

    print(f"Saved {len(result)} games to {output_file}")


def setup_playwright_browsers():
    """Install Playwright browsers (chromium and firefox)."""
    print("Setting up Playwright browsers...")
    try:
        result = subprocess.run(
            [__import__("sys").executable, "-m", "playwright", "install", "chromium", "firefox"],
            check=True,
            capture_output=True,
            text=True,
        )
        print("✓ Playwright browsers installed")
        return True
    except subprocess.CalledProcessError as e:
        print(f"✗ Failed to install Playwright browsers")
        print(e.stderr)
        return False
    except Exception as e:
        print(f"✗ Error setting up browsers: {e}")
        return False
