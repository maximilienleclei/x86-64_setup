import signal
import os
from utils.shell import run_cmd

def z_cleanup(main_disk: str | None = None):
    original_sigint = signal.signal(signal.SIGINT, signal.SIG_IGN)

    try:
        run_cmd("umount -R /mnt/build")
        run_cmd("rm -r /mnt/build")

        run_cmd("mkdir -p /mnt/btrfs_root")
        run_cmd(f"mount /dev/mapper/root /mnt/btrfs_root")

        if os.path.exists("/mnt/btrfs_root/@clean"):
            run_cmd("btrfs subvolume delete -R -c /mnt/btrfs_root/@clean")

        run_cmd("btrfs subvolume snapshot /mnt/btrfs_root/@build /mnt/btrfs_root/@clean")
        run_cmd("btrfs subvolume delete -R /mnt/btrfs_root/@build")
        run_cmd("umount -R /mnt/btrfs_root")
        run_cmd("rm -r /mnt/btrfs_root")

        if main_disk:
            run_cmd("cryptsetup close root", exit_on_non_zero_returncode=False)
            run_cmd(f"partprobe {main_disk}", exit_on_non_zero_returncode=False)
    finally:
        signal.signal(signal.SIGINT, original_sigint)
