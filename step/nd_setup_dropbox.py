"""Dropbox: sandboxed wrapper, state kept under ~/app/Dropbox, session startup.

The work is done by the ``nd?_`` modules; this module runs them in order.
"""

from step.nda_install_dropbox_wrappers import (
    _install_dropbox_browser_wrapper,
    _install_dropbox_wrapper,
)
from step.ndb_setup_dropbox_autostart import (
    _setup_dropbox_autostart,
    _setup_dropbox_browser_handler,
)
from step.ndc_relocate_dropbox_state import (
    _relocate_dropbox_directory,
    _setup_dropbox_state_paths,
)

__all__ = [
    "nd_setup_dropbox",
    "_install_dropbox_browser_wrapper",
    "_install_dropbox_wrapper",
    "_relocate_dropbox_directory",
    "_setup_dropbox_autostart",
    "_setup_dropbox_browser_handler",
    "_setup_dropbox_state_paths",
]


def nd_setup_dropbox(username: str) -> None:
    """Orchestrate Dropbox state migration, wrappers, and session startup."""
    _setup_dropbox_state_paths(username)
    _install_dropbox_wrapper(username)
    _install_dropbox_browser_wrapper(username)
    _setup_dropbox_autostart(username)
