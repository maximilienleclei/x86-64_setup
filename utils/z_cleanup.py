from utils.shell import run_cmd


# Cleanup resources on failure to allow re-running install without reboot
def cleanup_install(main_disk: str):
    run_cmd("umount /mnt/boot", exit_on_non_zero_returncode=False)
    run_cmd("umount /mnt/persist", exit_on_non_zero_returncode=False)
    run_cmd("umount /mnt", exit_on_non_zero_returncode=False)
    run_cmd("cryptsetup close root", exit_on_non_zero_returncode=False)
    run_cmd(f"partprobe {main_disk}", exit_on_non_zero_returncode=False)


# Cleanup resources on failure to allow re-running rebuild without reboot
def cleanup_rebuild():
    run_cmd("umount /mnt/rebuild/boot", exit_on_non_zero_returncode=False)
    run_cmd("umount /mnt/rebuild", exit_on_non_zero_returncode=False)
    run_cmd("umount /mnt/btrfs_root", exit_on_non_zero_returncode=False)
