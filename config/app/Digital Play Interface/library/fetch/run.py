#!/usr/bin/env python3
"""Run all scrapers in order."""

import json
import logging
import subprocess
import sys
from pathlib import Path

log = logging.getLogger("library.fetch.run")

sys.path.insert(0, str(Path(__file__).parent))
from utils import setup_playwright_browsers

SCRIPT_DIR = Path(__file__).parent / "source"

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
    if not setup_playwright_browsers():
        sys.exit(1)

    for group_name, scripts in SCRAPERS:
        log.info(f"\n=== {group_name} ===")
        for script in scripts:
            script_path = SCRIPT_DIR / script
            log.info(f"Running {script}...")
            result = subprocess.run([sys.executable, script_path])
            if result.returncode != 0:
                log.info(f"  Failed with code {result.returncode}")


def verify():
    log.info("\n=== Verification ===")
    for f in sorted(SCRIPT_DIR.glob("*.json")):
        try:
            data = json.loads(f.read_text())
        except json.JSONDecodeError as e:
            log.warning(f"Skipping {f.name}: invalid JSON: {e}")
            log.info(f"{f.name}: ✗ invalid JSON")
            continue
        if not isinstance(data, list):
            continue

        # Handle both games (with "title") and franchises (with "franchise")
        names = []
        for g in data:
            if isinstance(g, dict):
                name = g.get("title") or g.get("franchise")
                if name:
                    names.append(name)

        dupes = len(names) - len(set(names))
        status = "✓" if dupes == 0 else f"✗ {dupes} dupes"

        # Use appropriate label
        label = "franchises" if "franchise" in f.name else "games"
        log.info(f"{f.name}: {len(data)} {label} {status}")


def get_all_scripts():
    """Flatten SCRAPERS into list of (group_name, script_name) tuples."""
    all_scripts = []
    for group_name, scripts in SCRAPERS:
        for script in scripts:
            all_scripts.append((group_name, script))
    return all_scripts


def run_specific_scrapers(script_names: list[str]):
    """Run specific scrapers by name."""
    if not setup_playwright_browsers():
        sys.exit(1)

    all_scripts = get_all_scripts()
    script_map = {script: group for group, script in all_scripts}

    for script_name in script_names:
        script_name_clean = script_name if script_name.endswith('.py') else f"{script_name}.py"
        if script_name_clean not in script_map:
            log.info(f"✗ Unknown scraper: {script_name}")
            continue

        group_name = script_map[script_name_clean]
        script_path = SCRIPT_DIR / script_name_clean
        log.info(f"\n=== {group_name} ===")
        log.info(f"Running {script_name_clean}...")
        result = subprocess.run([sys.executable, script_path])
        if result.returncode != 0:
            log.info(f"  Failed with code {result.returncode}")


def run_from_scraper(start_script: str):
    """Run all scrapers starting from a specific one."""
    if not setup_playwright_browsers():
        sys.exit(1)

    all_scripts = get_all_scripts()
    script_names = [script for _, script in all_scripts]

    start_script_clean = start_script if start_script.endswith('.py') else f"{start_script}.py"
    if start_script_clean not in script_names:
        log.info(f"✗ Unknown scraper: {start_script}")
        log.info(f"Available scrapers: {', '.join(script_names)}")
        sys.exit(1)

    start_idx = script_names.index(start_script_clean)

    for i, (group_name, script) in enumerate(all_scripts[start_idx:], start=start_idx):
        script_path = SCRIPT_DIR / script
        log.info(f"\n=== {group_name} ===")
        log.info(f"Running {script}...")
        result = subprocess.run([sys.executable, script_path])
        if result.returncode != 0:
            log.info(f"  Failed with code {result.returncode}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Run game ranking scrapers")
    parser.add_argument("--scraper", "-s", help="Run a single scraper (e.g., backloggd_avg_rating.py)")
    parser.add_argument("--from", "-f", dest="from_scraper", help="Resume from a specific scraper")
    parser.add_argument("--list", "-l", action="store_true", help="List all available scrapers")

    args = parser.parse_args()

    if args.list:
        all_scripts = get_all_scripts()
        log.info("Available scrapers:")
        for group, script in all_scripts:
            log.info(f"  {script:<35} ({group})")
        sys.exit(0)

    if args.scraper:
        run_specific_scrapers([args.scraper])
    elif args.from_scraper:
        run_from_scraper(args.from_scraper)
    else:
        run_scrapers()

    verify()
