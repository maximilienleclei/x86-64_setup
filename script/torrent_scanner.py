#!/usr/bin/env python3
"""Scan ~/cloud/torrent/ for new .torrent files and add to qBittorrent via Web API.

Directory structure determines save path:
  ~/cloud/torrent/g/movies/action/file.torrent  ->  ~/local/storage/g/movies/action/
  ~/cloud/torrent/k/file.torrent                ->  ~/local/storage/k/
"""

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

WATCH_ROOT = Path.home() / "cloud/torrent"
STORAGE_ROOT = Path.home() / "local/storage"
API = "http://127.0.0.1:8080/api/v2"
STATE_FILE = Path.home() / "local/app/qBittorrent/.local/share/qBittorrent/scanner_state.json"


def _load_state() -> set[str]:
    try:
        return set(json.loads(STATE_FILE.read_text()))
    except (FileNotFoundError, json.JSONDecodeError):
        return set()


def _save_state(state: set[str]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(sorted(state)))


def _add_torrent(torrent_path: Path, save_path: str, category: str) -> bool:
    boundary = "----TorrentScannerBoundary"
    parts = []

    # Torrent file
    parts.append(f"--{boundary}\r\n".encode())
    parts.append(
        f'Content-Disposition: form-data; name="torrents"; filename="{torrent_path.name}"\r\n'.encode()
    )
    parts.append(b"Content-Type: application/x-bittorrent\r\n\r\n")
    parts.append(torrent_path.read_bytes())
    parts.append(b"\r\n")

    # Form fields
    for name, value in [
        ("savepath", save_path),
        ("category", category),
        ("autoTMM", "false"),
        ("stopped", "true"),
    ]:
        parts.append(f"--{boundary}\r\n".encode())
        parts.append(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
        )
        parts.append(value.encode())
        parts.append(b"\r\n")

    parts.append(f"--{boundary}--\r\n".encode())
    body = b"".join(parts)

    req = urllib.request.Request(
        f"{API}/torrents/add",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        resp = urllib.request.urlopen(req, timeout=10)
        return resp.status == 200
    except Exception as e:
        print(f"Failed to add {torrent_path.name}: {e}", file=sys.stderr)
        return False


def scan() -> None:
    if not WATCH_ROOT.exists():
        return

    # Check API availability - retry-friendly (no early exit on transient failure)
    try:
        urllib.request.urlopen(f"{API}/app/version", timeout=2)
    except Exception:
        return

    state = _load_state()
    changed = False

    # Clean up entries for deleted files
    for path_str in list(state):
        if not Path(path_str).exists():
            state.discard(path_str)
            changed = True

    for torrent_file in sorted(WATCH_ROOT.rglob("*.torrent")):
        key = str(torrent_file)
        if key in state:
            continue

        # Extract letter and remaining path from ~/cloud/torrent/{letter}/[subpath/]file.torrent
        rel = torrent_file.relative_to(WATCH_ROOT)
        parts = rel.parts
        if len(parts) < 2:
            continue  # .torrent must be inside a letter directory

        letter = parts[0]
        remaining = str(Path(*parts[1:-1])) if len(parts) > 2 else ""
        save_path = f"{STORAGE_ROOT}/{letter}/{remaining}".rstrip("/")

        if _add_torrent(torrent_file, save_path, letter):
            state.add(key)
            changed = True
            print(f"Added: {rel} -> {save_path}")

    if changed:
        _save_state(state)


if __name__ == "__main__":
    scan()
