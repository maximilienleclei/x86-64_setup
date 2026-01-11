from utils.shell import run_cmd


def z_cleanup_install(main_disk: str):
    run_cmd("umount /mnt/boot", exit_on_non_zero_returncode=False)
    run_cmd("umount /mnt/persist", exit_on_non_zero_returncode=False)
    run_cmd("umount /mnt", exit_on_non_zero_returncode=False)
    run_cmd("cryptsetup close root", exit_on_non_zero_returncode=False)
    run_cmd(f"partprobe {main_disk}", exit_on_non_zero_returncode=False)


def z_cleanup_rebuild(btrfs_root: str = "/mnt/btrfs_root", rebuild_mount: str = "/mnt/rebuild"):
    # Lazy unmount all submounts under rebuild_mount (proc, sys, dev, run, tmp, etc.)
    run_cmd(f"umount -l {rebuild_mount}/dev/pts", exit_on_non_zero_returncode=False)
    run_cmd(f"umount -l {rebuild_mount}/dev/shm", exit_on_non_zero_returncode=False)
    run_cmd(f"umount -l {rebuild_mount}/dev", exit_on_non_zero_returncode=False)
    run_cmd(f"umount -l {rebuild_mount}/sys/firmware/efi/efivars", exit_on_non_zero_returncode=False)
    run_cmd(f"umount -l {rebuild_mount}/sys", exit_on_non_zero_returncode=False)
    run_cmd(f"umount -l {rebuild_mount}/proc", exit_on_non_zero_returncode=False)
    run_cmd(f"umount -l {rebuild_mount}/run", exit_on_non_zero_returncode=False)
    run_cmd(f"umount -l {rebuild_mount}/tmp", exit_on_non_zero_returncode=False)
    run_cmd(f"umount -l {rebuild_mount}/etc/resolv.conf", exit_on_non_zero_returncode=False)
    run_cmd(f"umount -l {rebuild_mount}/boot", exit_on_non_zero_returncode=False)
    run_cmd(f"umount -l {rebuild_mount}", exit_on_non_zero_returncode=False)

    # Clear @rebuild_clean contents to allow deletion/rename
    run_cmd(f"rm -rf {btrfs_root}/@rebuild_clean/*", exit_on_non_zero_returncode=False)

    # Swap subvolumes: delete @clean, rename @rebuild_clean to @clean
    run_cmd(f"btrfs subvolume delete {btrfs_root}/@clean", exit_on_non_zero_returncode=False)
    run_cmd(f"mv {btrfs_root}/@rebuild_clean {btrfs_root}/@clean", exit_on_non_zero_returncode=False)

    # Lazy unmount btrfs root
    run_cmd(f"umount -l {btrfs_root}", exit_on_non_zero_returncode=False)
    