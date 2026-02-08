#!/usr/bin/env python3
"""qBittorrent setup and recovery management.

Usage:
    python bittorrent_setup.py init           Create all ~/cloud/torrent/ directories
    python bittorrent_setup.py status         List .torrent files per drive letter
    python bittorrent_setup.py migrate-flat   Show how to migrate ~/cloud/torrents/ to new structure
"""

import sys
from pathlib import Path

ALL_LETTERS = ["d", "e", "g", "h", "i", "j", "k", "l", "m", "n", "o"]
HOME = Path.home()
CLOUD_TORRENT = HOME / "cloud/torrent"


def init() -> None:
    """Create the full ~/cloud/torrent/ directory structure for all hosts."""
    for letter in ALL_LETTERS:
        d = CLOUD_TORRENT / letter
        d.mkdir(parents=True, exist_ok=True)
        print(f"  {d}")

    export_dir = HOME / "cloud/torrent-export"
    export_dir.mkdir(parents=True, exist_ok=True)
    print(f"  {export_dir}")
    print("\nDone. Nextcloud will sync these across all hosts.")


def status() -> None:
    """List .torrent files per drive letter."""
    if not CLOUD_TORRENT.exists():
        print("No ~/cloud/torrent/ directory found. Run 'init' first.")
        return

    total = 0
    for letter in sorted(ALL_LETTERS):
        letter_dir = CLOUD_TORRENT / letter
        if not letter_dir.exists():
            continue
        torrents = sorted(letter_dir.rglob("*.torrent"))
        if torrents:
            print(f"[{letter}] {len(torrents)} torrent(s):")
            for t in torrents:
                rel = t.relative_to(letter_dir)
                print(f"  {rel}")
            total += len(torrents)
        else:
            print(f"[{letter}] empty")

    print(f"\nTotal: {total} torrent(s)")


def migrate_flat() -> None:
    """Show migration instructions for old ~/cloud/torrents/ flat directory."""
    old_dir = HOME / "cloud/torrents"
    if not old_dir.exists():
        print(f"Old directory {old_dir} not found. Nothing to migrate.")
        return

    torrents = sorted(old_dir.glob("*.torrent"))
    if not torrents:
        print("No .torrent files to migrate.")
        return

    print(f"Found {len(torrents)} .torrent file(s) in {old_dir}:\n")
    for t in torrents:
        print(f"  {t.name}")

    print(f"\nTo migrate, move each .torrent to ~/cloud/torrent/{{letter}}/{{path}}/")
    print("based on where you want it downloaded.")
    print(f"\nExample: mv '{torrents[0]}' ~/cloud/torrent/g/movies/")


if __name__ == "__main__":
    commands = {"init": init, "status": status, "migrate-flat": migrate_flat}

    if len(sys.argv) < 2 or sys.argv[1] not in commands:
        print(__doc__)
        sys.exit(1 if len(sys.argv) >= 2 else 0)

    commands[sys.argv[1]]()
