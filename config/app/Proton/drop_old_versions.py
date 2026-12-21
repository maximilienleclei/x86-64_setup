"""Removes the Proton builds no game needs any more (1.6 GB each):

    drop_old_versions.py <~/app/Proton> [<build to keep> ...]

Kept: the KEPT newest ones, those a game was put back on or worked with last (games.json, written by the
Digital Play Interface: its play/proton.py), and those its prefixes were last used with (a game not played
since that file exists). Run by setup.sh during the build. Unsure (the file can't be read): none is removed."""

import json
import re
import shutil
import sys
from pathlib import Path

KEPT = 2


def version_key(name: str) -> list:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def needed(home: Path) -> set[str]:
    names: set[str] = set()
    try:
        games = json.loads((home / "games.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        games = {}
    for game in games.values():
        names.update(game.get("worked", []))
        names.add(game.get("use", ""))
    for info in home.glob("prefix/*/config_info"):
        names.update(re.findall(r"/version/([^/\n]+)/", info.read_text(errors="replace")))
    return names


def main() -> int:
    home = Path(sys.argv[1])
    builds = sorted((d for d in (home / "version").iterdir() if (d / "proton").is_file()),
                    key=lambda d: version_key(d.name))
    try:
        keep = needed(home) | set(sys.argv[2:])
    except (OSError, ValueError, AttributeError, TypeError) as e:
        print(f"Proton: every build kept ({e})", file=sys.stderr)
        return 0
    for build in builds[:-KEPT]:
        if build.name not in keep:
            print(f"Removing {build.name}: no game needs it")
            shutil.rmtree(build)
    return 0


if __name__ == "__main__":
    sys.exit(main())
