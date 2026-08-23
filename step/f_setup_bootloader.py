from pathlib import Path
from util.shell import run_cmd, chroot, write_file, build_path, BUILD_ROOT

PROJECT_ROOT = Path(__file__).parent.parent


def f_setup_bootloader(main_disk: str, kernel: str) -> None:
    """Install bootloader support and generate the build's initramfs."""
    del main_disk, kernel
    chroot("bootctl install")
    _install_impermanence_hooks()
    _configure_mkinitcpio()
    chroot("mkinitcpio -P")


def _install_impermanence_hooks() -> None:
    """Install custom initcpio hooks for impermanence (restore @ from @clean on boot)."""
    hooks_dir = PROJECT_ROOT / "initcpio_impermanence"
    bootlog_dir = PROJECT_ROOT / "initcpio_bootlog"
    initcpio_hooks = build_path("/usr/lib/initcpio/hooks")
    initcpio_install = build_path("/usr/lib/initcpio/install")
    run_cmd(f"cp {hooks_dir}/hook {initcpio_hooks}/impermanence")
    run_cmd(f"cp {hooks_dir}/install {initcpio_install}/impermanence")
    run_cmd(f"cp {bootlog_dir}/hook {initcpio_hooks}/bootlog")
    run_cmd(f"cp {bootlog_dir}/install {initcpio_install}/bootlog")


def _configure_mkinitcpio() -> None:
    """Configure mkinitcpio with required hooks for LUKS and impermanence."""
    hooks = (
        "base "              # Core initramfs, provides busybox/utilities
        "udev "              # Device manager, discovers hardware
        "microcode "         # Early CPU microcode updates
        "modconf "           # Kernel module configuration
        "kms "               # Early graphics modesetting (including i915)
        "keyboard "          # Keyboard input support (to type LUKS password)
        "block "             # Block device support (to access disks)
        "bootlog "           # Save initramfs diagnostics to the unencrypted EFI partition
        "encrypt "           # LUKS/dm-crypt support (unlocks /dev/mapper/root)
        "impermanence "      # Our custom hook (restores @ from @clean)
        "filesystems"        # Mounts root filesystem (must be after impermanence)
    )
    mkinitcpio_conf = build_path("/etc/mkinitcpio.conf")
    run_cmd(f"sed -i 's/^MODULES=.*/MODULES=(fat vfat)/' {mkinitcpio_conf}")
    run_cmd(f"sed -i 's/^HOOKS=.*/HOOKS=({hooks})/' {mkinitcpio_conf}")
