from pathlib import Path
from utils.shell import run_cmd
from utils.misc import get_partition

PROJECT_ROOT = Path(__file__).parent.parent


def f_setup_bootloader(main_disk: str, kernel: str, hostname: str = None):
    run_cmd(f"arch-chroot /mnt/build bootctl install")
    configure_loader()
    create_boot_entry(main_disk, kernel, hostname)
    install_impermanence_hooks()
    configure_mkinitcpio()
    run_cmd(f"arch-chroot /mnt/build mkinitcpio -P")


def configure_loader():
    loader_conf = """default arch.conf
timeout 10
console-mode max
editor no
"""
    run_cmd(f'echo "{loader_conf}" > /mnt/build/boot/loader/loader.conf')


def create_boot_entry(main_disk: str, kernel: str, hostname: str = None):
    # Get LUKS UUID by writing to temp file then reading it
    partition = get_partition(main_disk, 2)
    run_cmd(f"blkid -s UUID -o value {partition} > /tmp/luks_uuid")
    with open("/tmp/luks_uuid") as f:
        luks_uuid = f.read().strip()
    run_cmd("rm /tmp/luks_uuid")

    # Base kernel options
    options = f"cryptdevice=UUID={luks_uuid}:root:allow-discards root=/dev/mapper/root rootflags=subvol=@ rw"

    # Add AMD-specific optimizations for AMD hosts
    if hostname in ["desktop", "deck"]:
        options += " amd-pstate=passive"

    boot_entry = f"""title   Arch
linux   /vmlinuz-{kernel}
initrd  /initramfs-{kernel}.img
options {options}
"""
    run_cmd(f'echo "{boot_entry}" > /mnt/build/boot/loader/entries/arch.conf')


def install_impermanence_hooks():
    hooks_dir = PROJECT_ROOT / "initcpio_impermanence"
    run_cmd(f"cp {hooks_dir}/hook /mnt/build/usr/lib/initcpio/hooks/impermanence")
    run_cmd(f"cp {hooks_dir}/install /mnt/build/usr/lib/initcpio/install/impermanence")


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
    run_cmd(f"sed -i 's/^HOOKS=.*/HOOKS=({hooks})/' /mnt/build/etc/mkinitcpio.conf")
