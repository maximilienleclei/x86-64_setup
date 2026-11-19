"""Shared utilities for scrapers."""

import contextlib
import json
import re
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

CF_PROFILE_ROOT = Path.home() / ".cache" / "digital_play_interface" / "cf_profiles"


@contextlib.contextmanager
def cloudflare_browser(playwright, site: str, url: str, timeout: int = 300):
    """Yield a Playwright page for a Cloudflare-protected site.

    Playwright-launched browsers are flagged as automated, so the challenge
    loops forever even when solved by hand. Instead, start Chromium as a plain
    process (no automation flags) on `url`, wait - without attaching - until
    the challenge is solved by hand, then attach over CDP. The profile persists
    (outside the repo/Dropbox) so later scrapers for the same site reuse it.
    """
    profile = CF_PROFILE_ROOT / f"{site}_chromium"
    profile.mkdir(parents=True, exist_ok=True)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    proc = subprocess.Popen(
        [
            playwright.chromium.executable_path,
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            url,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    browser = None
    try:
        host = url.split("/")[2]
        print(f"  Opened browser on {host}; solve the Cloudflare challenge if shown (up to {timeout}s)...", flush=True)
        deadline = time.time() + timeout
        while True:
            if proc.poll() is not None:
                raise RuntimeError("Browser closed before the page loaded")
            if time.time() > deadline:
                raise TimeoutError("Cloudflare challenge was not solved in time")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2) as r:
                    tabs = json.load(r)
            except OSError:
                tabs = []
            titles = [t.get("title", "") for t in tabs if t.get("type") == "page" and host in t.get("url", "")]
            if titles and not any("just a moment" in t.lower() for t in titles) and all(titles):
                break
            time.sleep(1)
        print("  Challenge cleared, attaching", flush=True)
        time.sleep(2)

        browser = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        context = browser.contexts[0]
        pages = [p for p in context.pages if host in p.url]
        yield pages[0] if pages else context.new_page()
    finally:
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def wait_for_cloudflare(page, timeout: int = 300):
    """Block until a Cloudflare challenge is solved (by hand, in the open window)."""
    def blocked() -> bool:
        try:
            return "just a moment" in page.title().lower()
        except Exception:
            return True  # page is navigating

    if not blocked():
        return
    print(f"  Cloudflare challenge: solve it in the browser window (waiting up to {timeout}s)...", flush=True)
    deadline = time.time() + timeout
    while blocked():
        if time.time() > deadline:
            raise TimeoutError("Cloudflare challenge was not solved in time")
        time.sleep(1)
    print("  Challenge cleared", flush=True)
    time.sleep(2)


def title_key(title: str) -> str:
    """Case/trademark-insensitive key so "Life is Strange" == "Life Is Strange" == "Life is Strange™"."""
    return re.sub(r"[™®©]", "", title).replace("\u2019", "'").casefold().strip()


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
                key = title_key(game["title"])
                # On collisions (case-variant duplicates) prefer the entry that is currently ranked
                if key not in existing or game.get("curr_rank", -1) > 0:
                    existing[key] = game

    # Safety checks
    if len(games) < min_games:
        print(f"SKIPPED SAVE: Only {len(games)} games (minimum {min_games})")
        return
    if existing and len(games) < len(existing) * min_ratio:
        print(f"SKIPPED SAVE: {len(games)} games is less than {min_ratio*100:.0f}% of existing {len(existing)}")
        return

    new_keys = {title_key(g["title"]) for g in games}
    result = []

    # Games that fell off
    for key, game in existing.items():
        if key not in new_keys:
            prev_rank = game.get("curr_rank", -1)
            result.append({"title": game["title"], "curr_rank": -1, "prev_rank": prev_rank})

    # Current games
    for game in games:
        title = game["title"]
        curr_rank = game["rank"]
        prev_rank = existing.get(title_key(title), {}).get("curr_rank", curr_rank)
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
