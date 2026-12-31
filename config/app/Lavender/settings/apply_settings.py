#!/usr/bin/python
"""Put this repository's Lavender settings into its database, before it starts.

Run by its launcher (config/app/Lavender/Lavender.sh) before the app starts: the row of
config_data gets the values of settings.toml (installed beside this script), every other
column is left as the app wrote it. Before the app's first start there is no database yet:
nothing is done, and the settings are put in at the next start. A column this version of
the app lacks is skipped. Never stops the app from starting.
"""

import sqlite3
import sys
import tomllib
from pathlib import Path

DATABASE = Path("/home/max/app/Lavender/.local/share/io.github.iamprivacy.lrclocalget/db.sqlite3")
SETTINGS = Path(__file__).resolve().with_name("settings.toml")


def apply(path: Path, wanted: dict) -> list[str]:
    """The columns changed."""
    if not path.exists():
        return []
    db = sqlite3.connect(path, timeout=10)
    try:
        with db:
            cursor = db.execute("SELECT * FROM config_data LIMIT 1")
            row = cursor.fetchone()
            if row is None:
                return []
            current = dict(zip([c[0] for c in cursor.description], row))
            wanted = {k: int(v) if isinstance(v, bool) else v for k, v in wanted.items() if k in current}
            changed = [k for k, v in wanted.items() if current[k] != v]
            for key in changed:
                db.execute(f'UPDATE config_data SET "{key}" = ?', (wanted[key],))  # noqa: S608 - its own column names
    finally:
        db.close()
    return changed


def main() -> None:
    wanted = tomllib.loads(SETTINGS.read_text(encoding="utf-8"))
    try:
        if changed := apply(DATABASE, wanted):
            print(f"Lavender: put the repository's settings in {DATABASE}: {', '.join(changed)}", file=sys.stderr)
    except (OSError, sqlite3.Error) as error:
        print(f"Lavender: left {DATABASE} as it is: {error}", file=sys.stderr)


if __name__ == "__main__":
    main()
