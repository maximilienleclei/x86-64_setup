#!/usr/bin/python
"""Put this repository's Jellyfin Desktop settings into its profiles, before it starts.

Run by its launcher (config/app/Jellyfin Desktop/Jellyfin Desktop.sh) while the app is
stopped: each profile's jellyfin-desktop.conf gets the values of settings.toml (installed
beside this script), every other setting is left as the app wrote it. A profile not made
yet (the app's first start) gets them at the next start. Never stops the app from starting.
--web-client replaces settings.toml's web client address (the launcher's, when its proxy didn't start).
"""

import argparse
import json
import os
import sys
import tomllib
from pathlib import Path

PROFILES = Path("/home/max/app/Jellyfin Desktop/.local/share/jellyfin-desktop/profiles")
SETTINGS = Path(__file__).resolve().with_name("settings.toml")


def apply(conf: Path, wanted: dict[str, dict]) -> bool:
    """True when the file changed."""
    data = json.loads(conf.read_text(encoding="utf-8"))
    sections = data.setdefault("sections", {})
    changed = False
    for section, values in wanted.items():
        current = sections.setdefault(section, {})
        for key, value in values.items():
            if current.get(key) != value:
                current[key] = value
                changed = True
    if changed:
        temporary = conf.with_name(conf.name + ".new")
        temporary.write_text(json.dumps(data, indent=4) + "\n", encoding="utf-8")
        os.replace(temporary, conf)
    return changed


def main(arguments: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web-client", help="the web client's address, instead of settings.toml's")
    args = parser.parse_args(arguments)
    wanted = tomllib.loads(SETTINGS.read_text(encoding="utf-8"))
    if args.web_client:
        wanted.setdefault("main", {})["userWebClient"] = args.web_client
    for conf in sorted(PROFILES.glob("*/jellyfin-desktop.conf")):
        try:
            if apply(conf, wanted):
                print(f"Jellyfin Desktop: put the repository's settings back in {conf}", file=sys.stderr)
        except (OSError, ValueError) as error:
            print(f"Jellyfin Desktop: left {conf} as it is: {error}", file=sys.stderr)


if __name__ == "__main__":
    main()
