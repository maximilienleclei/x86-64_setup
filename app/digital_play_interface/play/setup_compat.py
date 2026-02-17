#!/usr/bin/env python3
"""Inject CompatToolMapping into a Steam config.vdf.

Ensures all games are forced through Proton so Steam downloads
Windows depots instead of Linux native ones.

Runs on every launcher startup but only writes when mappings are missing.

Usage:
    python3 setup_compat.py [config.vdf path]
"""

import re
import sys
from pathlib import Path

COMPAT_TOOL = "proton-cachyos-slr"

# All game app IDs to force through Proton.
APP_IDS = {
    10, 70, 220, 240, 340, 380, 400, 420, 440, 500, 550, 620, 730, 4000,
    8870, 8930, 12210, 13570, 22320, 22330, 22370, 22380, 32440, 32470,
    33230, 35140, 38400, 38410, 38420, 47790, 48000, 48700, 49520, 55230,
    105600, 107100, 107410, 203160, 204360, 205100, 207140, 208650, 209000,
    212500, 213670, 216150, 217200, 218230, 218620, 219150, 219740, 220200,
    220240, 222880, 223470, 224260, 225540, 227300, 230410, 232910, 236390,
    236850, 238320, 238460, 238960, 239030, 239140, 240720, 241930, 242550,
    242760, 244210, 249130, 250320, 250900, 251570, 252110, 252490, 252950,
    255710, 261570, 262060, 265930, 268500, 268910, 270880, 274190, 275850,
    285900, 286160, 286690, 287980, 288160, 289070, 291480, 291550, 292030,
    294000, 304050, 304390, 304430, 304930, 306130, 311690, 312530, 319630,
    322330, 323190, 323850, 327030, 335240, 341800, 346010, 346110, 349040,
    356190, 359550, 361420, 362890, 367520, 374320, 377160, 379430, 379720,
    380600, 381210, 383870, 386180, 386360, 386940, 391220, 391540, 397540,
    397900, 409710, 409720, 412830, 413150, 420530, 427410, 431240, 433340,
    433850, 434650, 435150, 437920, 438100, 444090, 444200, 447040, 457140,
    460950, 477160, 489830, 493340, 501300, 504230, 504370, 508440, 512900,
    518790, 524220, 529950, 538550, 546560, 548430, 550650, 552990, 553850,
    571740, 578080, 582010, 584400, 588430, 588650, 594570, 594650, 596500,
    601150, 602960, 611500, 632360, 632470, 638230, 641990, 646570, 674940,
    677620, 683320, 690640, 700330, 703080, 714010, 729040, 731490, 739630,
    761890, 766570, 774171, 774801, 813780, 815370, 837470, 850320, 880940,
    881100, 883710, 892970, 905340, 914710, 945360, 960090, 965680, 972660,
    976730, 996770, 1016920, 1037190, 1046930, 1049590, 1055540, 1057090,
    1082430, 1085660, 1089980, 1091500, 1092790, 1118200, 1128810, 1142710,
    1145360, 1151340, 1170880, 1172380, 1172470, 1172620, 1174180, 1203220,
    1213210, 1222140, 1222670, 1222680, 1237950, 1237970, 1238810, 1238820,
    1238840, 1238860, 1240440, 1243830, 1243960, 1244460, 1248130, 1282270,
    1284210, 1286830, 1288310, 1289310, 1304930, 1313140, 1318690, 1326470,
    1328670, 1343400, 1366540, 1407200, 1432050, 1449690, 1449850, 1454400,
    1476970, 1509960, 1517290, 1568400, 1568590, 1588010, 1599340, 1599600,
    1659040, 1665460, 1677740, 1782210, 1794680, 1812290, 1812390, 1824220,
    1826330, 1868140, 1966720, 2072450, 2073850, 2074920, 2134320, 2139460,
    2141910, 2231450, 2246340, 2263010, 2313250, 2358720, 2379780, 2420510,
    2429640, 2437170, 2488620, 2507950, 2524890, 2567870, 2709570, 2767030,
    2795000, 2807960, 2835570, 2923300, 2943650, 3097560, 3146520, 3240220,
    3241660, 3241970, 3527290, 3658110,
}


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


def inject_compat_mapping(config_path: Path) -> None:
    content = config_path.read_text()

    existing = get_existing_app_ids(content)
    missing = APP_IDS - existing
    if not missing:
        return

    # Merge: keep any extra IDs Steam added, plus ours
    all_ids = sorted(existing | APP_IDS)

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

    inject_compat_mapping(config_path)


if __name__ == "__main__":
    main()
