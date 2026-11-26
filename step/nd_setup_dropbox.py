"""Dropbox: state kept under ~/app/Dropbox and session startup.

The work is done by the ``nd?_`` modules; this module runs them in order.
The launchers (``app/Dropbox.sh``, ``app/DropboxBrowser.sh``) are installed
with the other app wrappers from config/apps.py.
"""

from step.ndb_setup_dropbox_autostart import (
    _setup_dropbox_autostart,
    _setup_dropbox_browser_handler,
)
from step.ndc_relocate_dropbox_state import (
    _relocate_dropbox_directory,
    _setup_dropbox_state_paths,
)
from step.ndd_exclude_all_dropbox import setup_dropbox_exclude_all

__all__ = [
    "nd_setup_dropbox",
    "_relocate_dropbox_directory",
    "_setup_dropbox_autostart",
    "_setup_dropbox_browser_handler",
    "_setup_dropbox_state_paths",
    "setup_dropbox_exclude_all",
]


def nd_setup_dropbox(username: str) -> None:
    """Orchestrate Dropbox state migration and session startup."""
    _setup_dropbox_state_paths(username)
    _setup_dropbox_autostart(username)
