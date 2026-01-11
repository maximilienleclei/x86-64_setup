import logging
import argparse
from contextlib import contextmanager
from pathlib import Path
from config.loader import load_config
from config.utils import detect_hostname
from utils import run_cmd, cleanup_rebuild
from utils.shell import get_partition
from utils.c_setup_os_core import setup_os_core
from utils.d_setup_bootloader import setup_bootloader
from utils.e_configure_system import configure_system

# Configure root logger to show all log levels (DEBUG and above)
logging.basicConfig(level=logging.DEBUG, format='%(levelname)s - %(name)s - %(message)s')

PROJECT_ROOT = Path(__file__).parent
CLEAN_MOUNT = "/mnt/clean"
REBUILD_MOUNT = "/mnt/rebuild"
BTRFS_ROOT = "/mnt/btrfs_root"


@contextmanager
def mount_clean():
    """Mount @clean subvolume for updates."""
    run_cmd(f"mkdir -p {CLEAN_MOUNT}")
    run_cmd(f"mount -o subvol=@clean /dev/mapper/root {CLEAN_MOUNT}")
    try:
        yield CLEAN_MOUNT
    finally:
        run_cmd(f"umount {CLEAN_MOUNT}")


def sync_dotfiles(username: str, hostname: str):
    """Sync dotfiles to live home and @clean home using rsync --delete."""
    dotfiles_dir = PROJECT_ROOT / "dotfiles"

    def rsync_to_home(home_path: str):
        # Sync dotfiles/all/ to home
        run_cmd(f"rsync -av --delete {dotfiles_dir}/all/ {home_path}/")
        # Sync hostname-specific dotfiles (overwrites if exists)
        host_dotfiles = dotfiles_dir / hostname
        if host_dotfiles.exists():
            run_cmd(f"rsync -av --delete {host_dotfiles}/ {home_path}/")

    # Sync to live home
    rsync_to_home(f"/home/{username}")
    # Sync to @clean home
    with mount_clean() as clean:
        rsync_to_home(f"{clean}/home/{username}")


def rebuild_clean(config):
    """Rebuild @clean from scratch - truly declarative."""
    # Mount btrfs root to access all subvolumes
    run_cmd(f"mkdir -p {BTRFS_ROOT}")
    run_cmd(f"mount /dev/mapper/root {BTRFS_ROOT}")

    # Delete old @rebuild_clean if exists, create fresh one
    run_cmd(f"btrfs subvolume delete {BTRFS_ROOT}/@rebuild_clean", exit_on_non_zero_returncode=False)
    run_cmd(f"btrfs subvolume create {BTRFS_ROOT}/@rebuild_clean")

    # Mount @rebuild_clean for setup
    run_cmd(f"mkdir -p {REBUILD_MOUNT}")
    run_cmd(f"mount -o subvol=@rebuild_clean /dev/mapper/root {REBUILD_MOUNT}")

    # Mount boot partition (needed for bootloader setup)
    run_cmd(f"mkdir -p {REBUILD_MOUNT}/boot")
    run_cmd(f"mount {get_partition(config.main_disk, 1)} {REBUILD_MOUNT}/boot")

    # Run all setup steps
    all_packages = config.packages.core + config.packages.extra
    setup_os_core(all_packages, root=REBUILD_MOUNT, is_live_iso=False)
    setup_bootloader(config.main_disk, config.kernel, root=REBUILD_MOUNT, install_bootctl=False)
    configure_system(
        config.username, config.password_hash, config.packages.extra,
        config.hostname, config.persisting_dirs, config.packages.sandboxed,
        root=REBUILD_MOUNT
    )

    # Unmount
    run_cmd(f"umount {REBUILD_MOUNT}/boot")
    run_cmd(f"umount {REBUILD_MOUNT}")

    # Swap subvolumes: delete @clean, rename @rebuild_clean to @clean
    run_cmd(f"btrfs subvolume delete {BTRFS_ROOT}/@clean")
    run_cmd(f"mv {BTRFS_ROOT}/@rebuild_clean {BTRFS_ROOT}/@clean")

    run_cmd(f"umount {BTRFS_ROOT}")
    print("Rebuild complete. Reboot to use new @clean.")


def main():
    parser = argparse.ArgumentParser(description="Rebuild @clean from scratch")
    parser.add_argument("--dotfiles_only", action="store_true", help="Only sync dotfiles to live and @clean home")
    args = parser.parse_args()

    hostname = detect_hostname()
    config = load_config(hostname)

    if args.dotfiles_only:
        sync_dotfiles(config.username, hostname)
        return

    try:
        rebuild_clean(config)
    except BaseException:
        cleanup_rebuild()
        raise

    cleanup_rebuild()


if __name__ == "__main__":
    main()
