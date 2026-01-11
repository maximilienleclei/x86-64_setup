from pathlib import Path
from utils.shell import run_cmd
from utils.misc import get_partition

PROJECT_ROOT = Path(__file__).parent.parent


def d_setup_bootloader(main_disk: str, kernel: str, root: str = "/mnt", install_bootctl: bool = True):
    """Setup bootloader. install_bootctl=False for rebuild (already installed)."""
    if install_bootctl:
        run_cmd(f"arch-chroot {root} bootctl install")

    configure_loader(root)
    create_boot_entry(main_disk, kernel, root)
    install_impermanence_hooks(root)
    configure_mkinitcpio(root)
    run_cmd(f"arch-chroot {root} mkinitcpio -P")


def configure_loader(root: str = "/mnt"):
    loader_conf = """default cachyos.conf
timeout 10
console-mode max
editor no
"""
    run_cmd(f'echo "{loader_conf}" > {root}/boot/loader/loader.conf')


def create_boot_entry(main_disk: str, kernel: str, root: str = "/mnt"):
    luks_uuid = run_cmd(f"blkid -s UUID -o value {get_partition(main_disk, 2)}").stdout.strip()

    boot_entry = f"""title   CachyOS
linux   /vmlinuz-{kernel}
initrd  /initramfs-{kernel}.img
options cryptdevice=UUID={luks_uuid}:root:allow-discards root=/dev/mapper/root rootflags=subvol=@ rw
"""
    run_cmd(f'echo "{boot_entry}" > {root}/boot/loader/entries/cachyos.conf')


def install_impermanence_hooks(root: str = "/mnt"):
    hooks_dir = PROJECT_ROOT / "initcpio_impermanence"
    run_cmd(f"cp {hooks_dir}/hook {root}/usr/lib/initcpio/hooks/impermanence")
    run_cmd(f"cp {hooks_dir}/install {root}/usr/lib/initcpio/install/impermanence")


def configure_mkinitcpio(root: str = "/mnt"):
    hooks = (
        "base "              # Core initramfs, provides busybox/utilities
        "udev "              # Device manager, discovers hardware
        "keyboard "          # Keyboard input support (to type LUKS password)
        "block "             # Block device support (to access disks)
        "encrypt "           # LUKS/dm-crypt support (unlocks /dev/mapper/root)
        "impermanence "      # Our custom hook (restores @ from @clean)
        "filesystems"        # Mounts root filesystem (must be after impermanence)
    )
    run_cmd(f"sed -i 's/^HOOKS=.*/HOOKS=({hooks})/' {root}/etc/mkinitcpio.conf")
