from pathlib import Path
from utils.shell import run_cmd

PROJECT_ROOT = Path(__file__).parent.parent


def setup_bootloader(main_disk: str, kernel: str):
    run_cmd("arch-chroot /mnt bootctl install")

    configure_loader()
    create_boot_entry(main_disk, kernel)
    install_impermanence_hooks()
    configure_mkinitcpio()
    run_cmd("arch-chroot /mnt mkinitcpio -P")


def configure_loader():
    loader_conf = """default cachyos.conf
timeout 10
console-mode max
editor no
"""
    run_cmd(f'echo "{loader_conf}" > /mnt/boot/loader/loader.conf')


def create_boot_entry(main_disk: str, kernel: str):
    luks_uuid = run_cmd(f"blkid -s UUID -o value {main_disk}p2").stdout.strip()

    boot_entry = f"""title   CachyOS
linux   /vmlinuz-{kernel}
initrd  /initramfs-{kernel}.img
options cryptdevice=UUID={luks_uuid}:root:allow-discards root=/dev/mapper/root rootflags=subvol=@ rw
"""
    run_cmd(f'echo "{boot_entry}" > /mnt/boot/loader/entries/cachyos.conf')


def install_impermanence_hooks():
    hooks_dir = PROJECT_ROOT / "initcpio_impermanence"
    run_cmd(f"cp {hooks_dir}/hook /mnt/usr/lib/initcpio/hooks/impermanence")
    run_cmd(f"cp {hooks_dir}/install /mnt/usr/lib/initcpio/install/impermanence")


def configure_mkinitcpio():
    hooks = (
        "base "              # Core initramfs, provides busybox/utilities
        "udev "              # Device manager, discovers hardware
        "keyboard "          # Keyboard input support (to type LUKS password)
        "block "             # Block device support (to access disks)
        "encrypt "           # LUKS/dm-crypt support (unlocks /dev/mapper/root)
        "impermanence "      # Our custom hook (restores @ from @clean)
        "filesystems"        # Mounts root filesystem (must be after impermanence)
    )
    run_cmd(f"sed -i 's/^HOOKS=.*/HOOKS=({hooks})/' /mnt/etc/mkinitcpio.conf")
