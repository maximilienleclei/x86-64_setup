from utils.shell import run_cmd


def z_cleanup_install(main_disk: str):
    run_cmd("umount /mnt/boot", exit_on_non_zero_returncode=False)
    run_cmd("umount /mnt/persist", exit_on_non_zero_returncode=False)
    run_cmd("umount /mnt", exit_on_non_zero_returncode=False)
    run_cmd("cryptsetup close root", exit_on_non_zero_returncode=False)
    run_cmd(f"partprobe {main_disk}", exit_on_non_zero_returncode=False)


def z_cleanup_rebuild(btrfs_root: str = "/mnt/btrfs_root", rebuild_mount: str = "/mnt/rebuild"):
    run_cmd(f"umount {rebuild_mount}/boot", exit_on_non_zero_returncode=False)
    run_cmd(f"umount {rebuild_mount}", exit_on_non_zero_returncode=False)

    # Swap subvolumes: delete @clean, rename @rebuild_clean to @clean
    run_cmd(f"btrfs subvolume delete {btrfs_root}/@clean")
    run_cmd(f"mv {btrfs_root}/@rebuild_clean {btrfs_root}/@clean")

    run_cmd(f"umount {btrfs_root}")
    