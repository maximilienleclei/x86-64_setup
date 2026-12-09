"""Log files, so that a run started from the menu (whose output goes nowhere)
leaves a trace, in paths.LOG_DIR:

- interface-YYYY-MM-DD.log: the interface's own log, one file a day, the last
  KEEP_DAYS days kept;
- games/<normalized title>.log: everything a game's start command printed (the
  before_launch hook, the install scripts, Proton, the game), its last run only.
"""

import logging
import sys
from datetime import date, timedelta
from pathlib import Path

from paths import LOG_DIR

KEEP_DAYS = 14
FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


def setup(log_dir: Path = LOG_DIR, today: date | None = None) -> Path | None:
    """Log to stderr and to today's file (None: it couldn't be opened); older files pruned."""
    today = today or date.today()
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    path: Path | None = log_dir / f"interface-{today.isoformat()}.log"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(path, encoding="utf-8"))
        oldest = (today - timedelta(days=KEEP_DAYS - 1)).isoformat()
        for old in log_dir.glob("interface-*.log"):
            if old.name[len("interface-"):-len(".log")] < oldest:
                old.unlink(missing_ok=True)
    except OSError:
        path = None
    logging.basicConfig(level=logging.INFO, format=FORMAT, datefmt="%H:%M:%S", handlers=handlers, force=True)
    return path


def game_log(normalized_title: str, log_dir: Path | None = None) -> Path:
    return (log_dir or LOG_DIR) / "games" / (normalized_title.replace("/", "_").lstrip(".") + ".log")
