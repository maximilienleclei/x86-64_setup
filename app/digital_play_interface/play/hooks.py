"""Optional personal hooks: executables in paths.HOOKS_DIR (data/hooks/, personal
like the rest of data/) that the interface runs at a few moments. None is needed;
a missing or non-executable one is skipped, and a failing one stops nothing.

- before_launch <online|offline> <Steam app ID, or 0> <game folder>...: in a
  Windows game's start command, just before the game itself (play/launch.py).
- after_install <Steam app ID> <game folder>: once a storage install (steamcmd)
  has finished, in its job (play/storage.py).
"""

import logging
import os
import shlex
import subprocess
from pathlib import Path

from paths import HOOKS_DIR

log = logging.getLogger("play.hooks")

TIMEOUT_S = 600


def hook(name: str, hooks_dir: Path | None = None) -> Path | None:
    path = (hooks_dir or HOOKS_DIR) / name
    return path if path.is_file() and os.access(path, os.X_OK) else None


def command_prefix(name: str, *args: str, hooks_dir: Path | None = None) -> str:
    """Shell text that runs the hook, to put before a command ("" without it)."""
    path = hook(name, hooks_dir)
    if path is None:
        return ""
    return " ".join(shlex.quote(str(a)) for a in (path, *args)) + "; "


def run(name: str, *args: str, hooks_dir: Path | None = None):
    """Run the hook and wait for it (never on the UI thread)."""
    path = hook(name, hooks_dir)
    if path is None:
        return
    try:
        result = subprocess.run([str(path), *map(str, args)], capture_output=True, text=True,
                                timeout=TIMEOUT_S, stdin=subprocess.DEVNULL)
        log.info(f"Hook {name}: exit {result.returncode}\n{result.stdout}{result.stderr}".rstrip())
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning(f"Hook {name} failed: {e}")
