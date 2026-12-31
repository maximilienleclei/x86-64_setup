#!/usr/bin/python
"""Put this repository's Waves settings into its settings files, before it starts.

Run by its launcher (config/app/Waves/Waves.sh) while the app is stopped: settings.json
gets the top-level values of settings.toml (installed beside this script), waves.json those
of its [app] table; every other setting is left as the app wrote it. Before the app's first
start there is none yet: one is made with these alone, the app adds its defaults. Never stops
the app from starting.
"""

import json
import os
import sys
import tomllib
from pathlib import Path

SETTINGS_JSON = Path("/home/max/app/Waves/.config/Waves/settings.json")  # The downloads'
APP_JSON = Path("/home/max/app/Waves/.config/Waves/waves.json")  # The window's
SETTINGS = Path(__file__).resolve().with_name("settings.toml")


def apply(path: Path, wanted: dict) -> bool:
    """True when the file changed."""
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    changed = {k: v for k, v in wanted.items() if data.get(k) != v}
    if not changed and path.exists():
        return False
    data.update(changed)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".new")
    # Its sign-in's neighbour: readable by the user alone, as the app keeps it
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    os.replace(temporary, path)
    return True


def main() -> None:
    wanted = tomllib.loads(SETTINGS.read_text(encoding="utf-8"))
    app = wanted.pop("app", {})
    for path, values in ((SETTINGS_JSON, wanted), (APP_JSON, app)):
        try:
            if values and apply(path, values):
                print(f"Waves: put the repository's settings in {path}", file=sys.stderr)
        except (OSError, ValueError) as error:
            print(f"Waves: left {path} as it is: {error}", file=sys.stderr)


if __name__ == "__main__":
    main()
