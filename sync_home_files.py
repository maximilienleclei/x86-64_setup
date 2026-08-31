import logging
import os
import sys
from contextlib import contextmanager
from pathlib import Path


_DROPBOX_ROOT = Path("/home/max/cloud/Dropbox").resolve()
_USER_RUNTIME_ROOT = Path("/home/max/.cache")
_ROOT_RUNTIME_ROOT = Path("/var/tmp/arch-setup")


def _is_inside_dropbox(path: Path) -> bool:
    try:
        return path.expanduser().resolve().is_relative_to(_DROPBOX_ROOT)
    except (OSError, RuntimeError, ValueError):
        return False


def _configure_python_runtime() -> None:
    """Set safe runtime locations before importing the project modules."""
    runtime_root = (
        _ROOT_RUNTIME_ROOT if os.geteuid() == 0 else _USER_RUNTIME_ROOT
    )

    pycache_prefix = os.environ.get("PYTHONPYCACHEPREFIX")
    if not pycache_prefix or _is_inside_dropbox(Path(pycache_prefix)):
        pycache_prefix = str(runtime_root / "python")
    os.environ["PYTHONPYCACHEPREFIX"] = pycache_prefix
    sys.pycache_prefix = pycache_prefix

    cache_home = os.environ.get("XDG_CACHE_HOME")
    if not cache_home or _is_inside_dropbox(Path(cache_home)):
        os.environ["XDG_CACHE_HOME"] = str(runtime_root)

    temp_dir = os.environ.get("TMPDIR")
    if not temp_dir or _is_inside_dropbox(Path(temp_dir)):
        os.environ["TMPDIR"] = "/tmp"


_configure_python_runtime()


from util.shell import run_cmd
from util.dot_desktop import remove_uninstalled_desktop_files
from config.loader import load_config
from config.util import detect_hostname
from step.m_copy_home_files import _remove_obsolete_home_desktop_files

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.DEBUG, format='%(levelname)s - %(name)s - %(message)s')

PROJECT_ROOT = Path(__file__).parent
CLEAN_MOUNT = "/mnt/clean"


@contextmanager
def mount_clean():
    """Mount @clean subvolume for updates."""
    run_cmd(f"mkdir -p {CLEAN_MOUNT}")
    run_cmd(f"mount -o subvol=@clean /dev/mapper/root {CLEAN_MOUNT}")
    try:
        yield CLEAN_MOUNT
    finally:
        run_cmd(f"umount {CLEAN_MOUNT}")
        run_cmd(f"rm -r {CLEAN_MOUNT}")


if __name__ == "__main__":

    if os.geteuid() != 0:                                                                                                                                 
        logger.error("This script must be run with sudo")                                                                                                 
        sys.exit(1)

    hostname = detect_hostname()
    config = load_config(hostname)

    logger.info(f"Syncing home files for {config.username} ({hostname})")

    home_file_dir = PROJECT_ROOT / "home_file"

    def rsync_to_home(home_path: str):
        # Sync home_file/all/ to home
        run_cmd(f"rsync -av {home_file_dir}/all/ {home_path}/")
        # Sync hostname-specific home files (overwrites if exists)
        host_home_file = home_file_dir / hostname
        if host_home_file.exists():
            run_cmd(f"rsync -av {host_home_file}/ {home_path}/")

    # Sync to live home
    live_home = f"/home/{config.username}"
    rsync_to_home(live_home)
    _remove_obsolete_home_desktop_files(
        Path(live_home) / ".local/share/applications"
    )
    remove_uninstalled_desktop_files(
        Path(live_home) / ".local/share/applications", run_cmd
    )

    # Sync to @clean home via mount
    with mount_clean() as clean:
        clean_home = f"{clean}/home/{config.username}"
        rsync_to_home(clean_home)
        _remove_obsolete_home_desktop_files(
            Path(clean_home) / ".local/share/applications"
        )
        remove_uninstalled_desktop_files(
            Path(clean_home) / ".local/share/applications", run_cmd
        )

    logger.info("Home files synced successfully")
