"""Helpers shared by the Plasma configuration steps (``build/o*``)."""

from pathlib import Path

from util.shell import build_path, copy_project_file

# Plasma runs each ``*.js`` file in this directory once per user, at the first
# login after the file appears (it records finished scripts in the user's
# plasmashellrc). An existing script that already ran is never re-run, so
# changing behaviour requires a new file name (see ``setup_weather_widget_v4.js``).
PLASMA_UPDATES_DIR = "/usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates"

# Where the scripts live in this repository.
PLASMA_UPDATE_SOURCES = "config/system/Plasma/updates"


def plasma_updates_dir() -> Path:
    """Return (and create) the first-login update-script directory in the build."""
    updates_dir = build_path(PLASMA_UPDATES_DIR)
    updates_dir.mkdir(parents=True, exist_ok=True)
    return updates_dir


def install_plasma_update(name: str, source: str | None = None) -> None:
    """Install a first-login script from ``config/system/Plasma/updates/``.

    Args:
        name: File name the script is installed under. Plasma runs each name
            once per user.
        source: File name in ``config/system/Plasma/updates/`` when it differs from
            ``name`` (to re-run an existing script under a new name).
    """
    copy_project_file(
        f"{PLASMA_UPDATE_SOURCES}/{source or name}",
        plasma_updates_dir() / name,
    )
