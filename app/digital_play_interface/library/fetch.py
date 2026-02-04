#!/usr/bin/env python3
"""Run all scrapers in order."""

import json
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).parent / "fetch"

SCRAPERS = [
    ("Backloggd (slow - visits each game page)", [
        "backloggd_avg_rating.py",
        "backloggd_num_plays.py",
    ]),
    ("Gamalytic", [
        "gamalytic_copies_sold.py",
        "gamalytic_revenue.py",
    ]),
    ("Grouvee", [
        "grouvee_custom_top.py",
    ]),
    ("HLTB", [
        "hltb_num_completions.py",
        "hltb_num_reviews.py",
        "hltb_avg_rating.py",
    ]),
    ("SteamDB (may need separate runs if Cloudflare blocks)", [
        "steamdb_avg_rating.py",
        "steamdb_num_reviews.py",
        "steamdb_peak_players.py",
    ]),
    ("Steam250", [
        "steam250_custom_top.py",
        "steam250_num_reviews.py",
    ]),
    ("Steam (custom popular)", [
        "steam_custom_popular.py",
    ]),
    ("Wikipedia", [
        "wikipedia_copies_sold.py",
        "wikipedia_franchise_sales.py",
    ]),
]


def run_scrapers():
    for group_name, scripts in SCRAPERS:
        print(f"\n=== {group_name} ===")
        for script in scripts:
            script_path = SCRIPT_DIR / script
            print(f"Running {script}...")
            result = subprocess.run([sys.executable, script_path])
            if result.returncode != 0:
                print(f"  Failed with code {result.returncode}")


def verify():
    print("\n=== Verification ===")
    for f in sorted(SCRIPT_DIR.glob("*.json")):
        data = json.loads(f.read_text())
        if not isinstance(data, list):
            continue
        titles = [g.get("title", "") for g in data if isinstance(g, dict)]
        dupes = len(titles) - len(set(titles))
        status = "✓" if dupes == 0 else f"✗ {dupes} dupes"
        print(f"{f.name}: {len(data)} games {status}")


if __name__ == "__main__":
    run_scrapers()
    verify()
