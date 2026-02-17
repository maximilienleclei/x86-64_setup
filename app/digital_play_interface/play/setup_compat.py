#!/usr/bin/env python3
"""Inject CompatToolMapping into a Steam config.vdf.

Ensures all games are forced through Proton so Steam downloads
Windows depots instead of Linux native ones.

Runs on every launcher startup but only writes when mappings are missing.

Usage:
    python3 setup_compat.py [config.vdf path]
"""

import json
import re
import sys
from pathlib import Path

COMPAT_TOOL = "proton-cachyos-slr"
_DB_PATH = Path(__file__).parent / "compat_app_ids.json"


def load_app_ids() -> set[int]:
    if _DB_PATH.exists():
        return set(json.loads(_DB_PATH.read_text()))
    return set()


def save_app_ids(app_ids: set[int]) -> None:
    _DB_PATH.write_text(json.dumps(sorted(app_ids), indent=2) + "\n")


def update_app_ids_from_steam() -> set[int]:
    """Merge app IDs from installed Steam manifests into the database."""
    from play.list_steam_games import scan_steam_manifests

    app_ids = load_app_ids()
    steam_ids = {int(data["appid"]) for data in scan_steam_manifests().values()}
    new = steam_ids - app_ids
    if new:
        app_ids |= new
        save_app_ids(app_ids)
        print(f"setup_compat: added {len(new)} new app IDs from Steam ({len(app_ids)} total)")
    return app_ids


def get_existing_app_ids(content: str) -> set[int]:
    """Extract app IDs already present in CompatToolMapping."""
    if '"CompatToolMapping"' not in content:
        return set()
    start = content.index('"CompatToolMapping"')
    brace_pos = content.index("{", start)
    depth = 1
    pos = brace_pos + 1
    while depth > 0:
        if content[pos] == "{":
            depth += 1
        elif content[pos] == "}":
            depth -= 1
        pos += 1
    section = content[brace_pos:pos]
    return {int(m) for m in re.findall(r'^\s*"(\d+)"', section, re.MULTILINE)}


def build_compat_block(indent: str, app_ids: list[int]) -> str:
    """Build the CompatToolMapping VDF block."""
    lines = [f'{indent}"CompatToolMapping"', f"{indent}{{"]
    for app_id in sorted(app_ids):
        lines.append(f'{indent}\t"{app_id}"')
        lines.append(f"{indent}\t{{")
        lines.append(f'{indent}\t\t"name"\t\t"{COMPAT_TOOL}"')
        lines.append(f'{indent}\t\t"config"\t\t""')
        lines.append(f'{indent}\t\t"priority"\t\t"250"')
        lines.append(f"{indent}\t}}")
    lines.append(f"{indent}}}")
    return "\n".join(lines)


def inject_compat_mapping(config_path: Path, app_ids: set[int]) -> None:
    content = config_path.read_text()

    existing = get_existing_app_ids(content)
    missing = app_ids - existing
    if not missing:
        return

    # Merge: keep any extra IDs Steam added, plus ours
    all_ids = sorted(existing | app_ids)

    if '"CompatToolMapping"' in content:
        start = content.index('"CompatToolMapping"')
        line_start = content.rfind("\n", 0, start) + 1
        indent = content[line_start:start]

        brace_pos = content.index("{", start)
        depth = 1
        pos = brace_pos + 1
        while depth > 0:
            if content[pos] == "{":
                depth += 1
            elif content[pos] == "}":
                depth -= 1
            pos += 1
        end = pos

        new_block = build_compat_block(indent, all_ids)
        content = content[:line_start] + new_block + "\n" + content[end:]
    else:
        siblings = ['"ShaderCacheManager"', '"DesktopShortcutCheck"', '"StartMenuShortcutCheck"']
        insert_before = None
        indent = ""
        for sib in siblings:
            if sib in content:
                idx = content.index(sib)
                line_start = content.rfind("\n", 0, idx) + 1
                indent = ""
                for ch in content[line_start:]:
                    if ch in " \t":
                        indent += ch
                    else:
                        break
                insert_before = line_start
                break

        if insert_before is not None:
            new_block = build_compat_block(indent, all_ids)
            content = content[:insert_before] + new_block + "\n" + content[insert_before:]
        else:
            print("setup_compat: could not find insertion point in config.vdf", file=sys.stderr)
            return

    backup = config_path.with_suffix(".vdf.bak")
    backup.write_text(config_path.read_text())
    config_path.write_text(content)
    print(f"setup_compat: added {len(missing)} compat mappings ({len(all_ids)} total)")


def main() -> None:
    if len(sys.argv) > 1:
        config_path = Path(sys.argv[1])
    else:
        config_path = Path("/home/maximilienleclei/local/app/Steam/.local/share/Steam/config/config.vdf")

    if not config_path.exists():
        return

    app_ids = update_app_ids_from_steam()
    inject_compat_mapping(config_path, app_ids)


if __name__ == "__main__":
    main()
