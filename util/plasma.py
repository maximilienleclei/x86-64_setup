"""Helpers shared by the Plasma configuration steps (``step/o*``)."""

from pathlib import Path

from util.shell import build_path

# Plasma runs each ``*.js`` file in this directory once per user, at the first
# login after the file appears (it records finished scripts in the user's
# plasmashellrc). An existing script that already ran is never re-run, so
# changing behaviour requires a new file name (see ``setup_weather_widget_v4.js``).
PLASMA_UPDATES_DIR = "/usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates"


def plasma_updates_dir() -> Path:
    """Return (and create) the first-login update-script directory in the build."""
    updates_dir = build_path(PLASMA_UPDATES_DIR)
    updates_dir.mkdir(parents=True, exist_ok=True)
    return updates_dir
