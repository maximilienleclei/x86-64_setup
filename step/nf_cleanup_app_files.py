from config.apps import vendor_desktop_files
from util.shell import build_path, remove_path


def _remove_sandboxed_apps_dot_desktop_files() -> None:
    """Remove packaged .desktop files of apps launched via our own launchers.

    The file names come from ``vendor_desktop_files`` in config/apps.py.
    """
    for name in vendor_desktop_files():
        remove_path(build_path(f"/usr/share/applications/{name}"))
