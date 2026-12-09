import logging
import os
import shlex
import sys
from contextlib import contextmanager
from pathlib import Path


# Proton Drive's folders (config/base.toml proton_drive_sync_only): the home is its folder
_SYNCED_ROOTS = tuple(Path(f"/home/max/{name}").resolve() for name in ("consume", "exist", "produce"))
_USER_RUNTIME_ROOT = Path("/home/max/.cache")
_ROOT_RUNTIME_ROOT = Path("/var/tmp/x86-64-setup")


def _is_inside_synced_folder(path: Path) -> bool:
    try:
        resolved = path.expanduser().resolve()
        return any(resolved.is_relative_to(root) for root in _SYNCED_ROOTS)
    except (OSError, RuntimeError, ValueError):
        return False


def _configure_python_runtime() -> None:
    """Set safe runtime locations before importing the project modules.

    build.py and sync_home_files.py each carry a copy of this block on
    purpose: it must run before the first project import, otherwise that
    import would already write bytecode into the Proton Drive-synced checkout.
    Keep the two copies identical.
    """
    runtime_root = (
        _ROOT_RUNTIME_ROOT if os.geteuid() == 0 else _USER_RUNTIME_ROOT
    )

    pycache_prefix = os.environ.get("PYTHONPYCACHEPREFIX")
    if not pycache_prefix or _is_inside_synced_folder(Path(pycache_prefix)):
        pycache_prefix = str(runtime_root / "python")
    os.environ["PYTHONPYCACHEPREFIX"] = pycache_prefix
    sys.pycache_prefix = pycache_prefix

    cache_home = os.environ.get("XDG_CACHE_HOME")
    if not cache_home or _is_inside_synced_folder(Path(cache_home)):
        os.environ["XDG_CACHE_HOME"] = str(runtime_root)

    temp_dir = os.environ.get("TMPDIR")
    if not temp_dir or _is_inside_synced_folder(Path(temp_dir)):
        os.environ["TMPDIR"] = "/tmp"


_configure_python_runtime()


from util.shell import run_cmd
from util.dot_desktop import install_hidden_menu, remove_uninstalled_desktop_files
from config.loader import load_config
from config.util import detect_hostname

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

    home_file_dir = PROJECT_ROOT / "config/home"

    def rsync_to_home(home_path: str):
        # Sync config/home/ to home
        run_cmd(f"rsync -av {shlex.quote(str(home_file_dir))}/ {home_path}/")
        # Sync hostname-specific home files (overwrites if exists)
        host_home_file = PROJECT_ROOT / "config/host" / hostname / "home"
        if host_home_file.exists():
            run_cmd(f"rsync -av {shlex.quote(str(host_home_file))}/ {home_path}/")

    # Sync to live home
    live_home = f"/home/{config.username}"
    rsync_to_home(live_home)
    install_hidden_menu(Path(live_home))
    remove_uninstalled_desktop_files(
        Path(live_home) / ".local/share/applications", run_cmd
    )

    # Sync to @clean home via mount
    with mount_clean() as clean:
        clean_home = f"{clean}/home/{config.username}"
        rsync_to_home(clean_home)
        install_hidden_menu(Path(clean_home))
        remove_uninstalled_desktop_files(
            Path(clean_home) / ".local/share/applications", run_cmd
        )

    logger.info("Home files synced successfully")
