#!/usr/bin/python
"""The per-platform RetroArch settings chosen for every device, written into the shared folder.

config/app/RetroArch/shared/ holds what was decided, as RetroArch's config/ folder lays it out:
- each shader preset (*.slangp), written as it is;
- a core's options (<core>.opt): only the options named there are set, the others RetroArch
  wrote (all of a core's, once its menu is opened) stay as they are;
- a core's override (<core>.cfg): the no-save-states settings (config/app/RetroArch/
  no-save-states.cfg) and those named there, set the same way;
- a controller profile (autoconfig/android/*.cfg, one RetroArch lacks, for the Android devices): written as
  it is, as a preset.

The shared folder (Proton Drive's consume/play/digital/app/RetroArch/config) is what the PCs'
RetroArch reads and what Syncthing gives the Android devices. Only the desktop writes it (the hub,
whose Syncthing serves the devices; the other PCs get it through Proton Drive): as the user, once
Proton Drive is ready at login (x86-64-setup-retroarch-settings.service), never in the build (root's
files would be uploaded), and only a file that differs. A setting changed in RetroArch's menu that
the repository names comes back at the next login. The build installs this script and what it
writes (build/ne_setup_app_data.py).
"""

import re
import sys
from pathlib import Path

# Where the build installs what config/app/RetroArch/shared/ and no-save-states.cfg hold
INSTALLED = Path("/usr/local/share/x86-64-setup/retroarch")
SOURCE = INSTALLED / "shared"
NO_SAVE_STATES = INSTALLED / "no-save-states.cfg"
SHARED = Path.home() / "consume/play/digital/app/RetroArch/config"
AUTOCONFIG = "autoconfig"  # The controller profiles' folder: whole files, no override
_SETTING = re.compile(r'^\s*([A-Za-z0-9_.+-]+)\s*=\s*"(.*)"\s*$')


def settings(text: str) -> dict[str, str]:
    """The `key = "value"` lines of a RetroArch file, comments and the rest left out."""
    found = {}
    for line in text.splitlines():
        match = _SETTING.match(line)
        if match:
            found[match.group(1)] = match.group(2)
    return found


def merged(existing: str, wanted: dict[str, str], header: str = "") -> str:
    """`existing` with each of `wanted` set: in place where it is, at the end where it isn't. A new
    file starts with `header` (the repository file's comments)."""
    if not existing.strip():
        return header + "".join(f'{key} = "{value}"\n' for key, value in wanted.items())
    lines, done = [], set()
    for line in existing.splitlines():
        match = _SETTING.match(line)
        if match and match.group(1) in wanted:
            key = match.group(1)
            if key not in done:
                lines.append(f'{key} = "{wanted[key]}"')
                done.add(key)
            continue
        lines.append(line)
    lines += [f'{key} = "{value}"' for key, value in wanted.items() if key not in done]
    return "\n".join(lines) + "\n"


def wanted_text(source: Path, existing: str, no_save_states: Path = NO_SAVE_STATES) -> str:
    """What the shared folder's copy of `source` should hold, given what it holds now."""
    text = source.read_text()
    if source.suffix not in (".opt", ".cfg") or AUTOCONFIG in source.parts:
        return text
    header = "".join(line + "\n" for line in text.splitlines() if line.startswith("#"))
    wanted = settings(text)
    if source.suffix == ".cfg":
        wanted = {**settings(no_save_states.read_text()), **wanted}
        header = "".join(line + "\n" for line in no_save_states.read_text().splitlines() if line.startswith("#")) + header
    return merged(existing, wanted, header)


def write_shared_settings(source: Path = SOURCE, target: Path = SHARED, no_save_states: Path = NO_SAVE_STATES) -> list[str]:
    """Write the chosen settings into the shared folder; return the files changed."""
    if not target.is_dir():
        print(f"{target} isn't here (Proton Drive not synced yet?): nothing written", flush=True)
        return []
    changed = []
    for file in sorted(path for path in source.rglob("*") if path.is_file()):
        relative = file.relative_to(source)
        destination = target / relative
        existing = destination.read_text() if destination.is_file() else ""
        text = wanted_text(file, existing, no_save_states)
        if text == existing:
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text)
        changed.append(str(relative))
    if changed:
        print(f"Written: {', '.join(changed)}", flush=True)
    return changed


if __name__ == "__main__":
    write_shared_settings()
    sys.exit(0)
