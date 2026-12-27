"""A game's processes: the one the interface started and every one under it, sandboxes included.

A window's process, as KWin tells it (ui/interface/game_window.py), may be its pid here or the one its sandbox
gives it (Wine's windows say their own pid, in the game's sandbox: x86-64_setup's config/app/Proton/Proton.sh
starts it in a pid namespace of its own): both are kept, from /proc/<pid>/status's NSpid.

Standard library only (no Qt).
"""

import os
from pathlib import Path

PROC = Path("/proc")


def _status(proc: Path, pid: str) -> tuple[int, list[int]] | None:
    """A process's parent and its pids, here first, then in each pid namespace it's in."""
    parent, pids = None, []
    try:
        with open(proc / pid / "status", encoding="utf-8", errors="replace") as status:
            for line in status:
                if line.startswith("PPid:"):
                    parent = int(line.split()[1])
                elif line.startswith("NSpid:"):
                    pids = [int(value) for value in line.split()[1:]]
                    break  # (After PPid)
    except (OSError, ValueError):
        return None
    if parent is None:
        return None
    return parent, pids or [int(pid)]


def pids(root: int, proc: Path = PROC) -> set[int]:
    """root and every process under it, each by its pid here and its pids in its pid namespaces. Reads all of
    /proc (some ms): off the UI thread."""
    children: dict[int, list[int]] = {}
    known: dict[int, list[int]] = {}
    try:
        entries = [entry.name for entry in os.scandir(proc) if entry.name.isdigit()]
    except OSError:
        return set()
    for name in entries:
        found = _status(proc, name)
        if found is None:
            continue
        parent, own = found
        known[int(name)] = own
        children.setdefault(parent, []).append(int(name))
    result: set[int] = set()
    waiting = [root]
    while waiting:
        pid = waiting.pop()
        if pid in known or pid == root:
            result.update(known.get(pid, [pid]))
            waiting.extend(children.get(pid, []))
    return result
