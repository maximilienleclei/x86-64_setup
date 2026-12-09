"""The per-platform RetroArch settings chosen for every device, written into the shared folder.

config/app/RetroArch/shared/ holds what was decided, as RetroArch's config/ folder lays it out:
- each shader preset (*.slangp), written as it is;
- a core's options (<core>.opt): only the options named there are set, the others RetroArch
  wrote (all of a core's, once its menu is opened) stay as they are;
- a core's override (<core>.cfg): the no-save-states settings (config/app/RetroArch/
  no-save-states.cfg) and those named there, set the same way.

The shared folder (Proton Drive's consume/play/digital/app/RetroArch/config) is what the PCs'
RetroArch reads and what Syncthing gives the Android devices. Only the desktop writes it (the hub,
whose Syncthing serves the devices; the other PCs get it through Proton Drive), and only a file
that differs: a setting changed in RetroArch's menu that the repository names comes back at the
next build. A machine without the folder (a fresh install, Proton Drive not synced yet) skips it.
"""

import logging
import os
import re
from pathlib import Path

from util.shell import PROJECT_ROOT

logger = logging.getLogger(__name__)

SOURCE = PROJECT_ROOT / "config/app/RetroArch/shared"
NO_SAVE_STATES = PROJECT_ROOT / "config/app/RetroArch/no-save-states.cfg"
SHARED = "consume/play/digital/app/RetroArch/config"  # In the home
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


def wanted_text(source: Path, existing: str) -> str:
    """What the shared folder's copy of `source` should hold, given what it holds now."""
    text = source.read_text()
    if source.suffix not in (".opt", ".cfg"):
        return text
    header = "".join(line + "\n" for line in text.splitlines() if line.startswith("#"))
    wanted = settings(text)
    if source.suffix == ".cfg":
        wanted = {**settings(NO_SAVE_STATES.read_text()), **wanted}
        header = "".join(line + "\n" for line in NO_SAVE_STATES.read_text().splitlines() if line.startswith("#")) + header
    return merged(existing, wanted, header)


def write_shared_settings(username: str, target: Path | None = None) -> list[str]:
    """Write the chosen settings into the shared folder; return the files changed."""
    target = target or Path(f"/home/{username}") / SHARED
    if not target.is_dir():
        logger.warning("%s isn't here (Proton Drive not synced yet?): RetroArch's shared settings not written", target)
        return []
    owner = target.stat()
    changed = []
    for source in sorted(path for path in SOURCE.rglob("*") if path.is_file()):
        relative = source.relative_to(SOURCE)
        destination = target / relative
        existing = destination.read_text() if destination.is_file() else ""
        text = wanted_text(source, existing)
        if text == existing:
            continue
        for folder in reversed(relative.parents[:-1]):
            if not (target / folder).is_dir():
                (target / folder).mkdir()
                os.chown(target / folder, owner.st_uid, owner.st_gid)
        destination.write_text(text)
        os.chown(destination, owner.st_uid, owner.st_gid)
        changed.append(str(relative))
    if changed:
        logger.info("RetroArch's shared settings written: %s", ", ".join(changed))
    return changed
