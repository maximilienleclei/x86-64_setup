"""QApplication setup."""

import os
import subprocess
import sys
from pathlib import Path

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication, QStyleFactory

from .theme import apply_theme

_ICON_PATH = Path(__file__).resolve().parent.parent / "icon.webp"

# Reference logical height: 1440p at 200% KDE scaling = 720
_REFERENCE_HEIGHT = 720


def in_desktop_session() -> bool:
    """Running in the (KDE) desktop; else on its own, e.g. under gamescope."""
    return os.environ.get("XDG_CURRENT_DESKTOP", "").upper() == "KDE"


def _ensure_scale_factor():
    """Set QT_SCALE_FACTOR in gamescope so the UI matches KDE's 200% scaling.

    Only acts when running under gamescope and no scale factor is already set.
    Queries the screen resolution and computes scale = height / 720.
    """
    if os.environ.get("QT_SCALE_FACTOR") or os.environ.get("QT_AUTO_SCREEN_SCALE_FACTOR"):
        return
    # KDE handles its own scaling; only intervene outside a desktop environment
    if in_desktop_session():
        return
    try:
        out = subprocess.check_output(["xdpyinfo"], text=True, timeout=2, stderr=subprocess.DEVNULL)
        for line in out.splitlines():
            if "dimensions:" in line:
                # "  dimensions:    2560x1440 pixels ..."
                height = int(line.split()[1].split("x")[1])
                scale = round(height / _REFERENCE_HEIGHT, 2)
                if scale > 0:
                    os.environ["QT_SCALE_FACTOR"] = str(scale)
                return
    except (subprocess.SubprocessError, ValueError, IndexError, FileNotFoundError):
        pass


def create_app() -> QApplication:
    """Create and configure the Qt application."""
    _ensure_scale_factor()
    app = QApplication(sys.argv)
    app.setStyle(QStyleFactory.create("Fusion"))
    app.setApplicationName("Digital Play Interface")
    app.setOrganizationName("digital_play_interface")
    if _ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(_ICON_PATH)))
    apply_theme(app)
    return app
