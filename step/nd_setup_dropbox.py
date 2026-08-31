from pathlib import Path

import step.nda_install_dropbox_wrappers as wrappers
import step.ndb_setup_dropbox_autostart as autostart
import step.ndc_relocate_dropbox_state as state
from util.shell import build_path, user_home, write_file


def nd_setup_dropbox(username: str) -> None:
    """Orchestrate Dropbox state migration, wrappers, and session startup."""
    _setup_dropbox_state_paths(username)
    _install_dropbox_wrapper(username)
    _install_dropbox_browser_wrapper(username)
    _setup_dropbox_autostart(username)


def _install_dropbox_wrapper(username: str) -> None:
    """Forward installation of the sandboxed Dropbox wrapper."""
    wrappers._install_dropbox_wrapper(
        username,
        build_path_fn=build_path,
        write_file_fn=write_file,
    )


def _install_dropbox_browser_wrapper(username: str) -> None:
    """Forward installation of the Dropbox browser wrapper."""
    wrappers._install_dropbox_browser_wrapper(
        username,
        build_path_fn=build_path,
        write_file_fn=write_file,
    )


def _setup_dropbox_autostart(username: str) -> None:
    """Forward Dropbox's graphical-session service setup."""
    autostart._setup_dropbox_autostart(
        username,
        build_path_fn=build_path,
        user_home_fn=user_home,
        write_file_fn=write_file,
    )


def _setup_dropbox_browser_handler(username: str) -> None:
    """Forward Dropbox's private HOME browser association setup."""
    autostart._setup_dropbox_browser_handler(
        username,
        user_home_fn=user_home,
        write_file_fn=write_file,
    )


def _setup_dropbox_state_paths(username: str) -> None:
    """Forward Dropbox state migration into app-local storage."""
    state._setup_dropbox_state_paths(username, user_home_fn=user_home)


def _relocate_dropbox_directory(source: Path, target: Path) -> None:
    """Forward relocation of one Dropbox state directory."""
    state._relocate_dropbox_directory(source, target)
