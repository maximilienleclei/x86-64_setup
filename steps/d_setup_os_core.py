import logging
from utils.shell import run_cmd, write_file, build_path, BUILD_ROOT, HostName
from utils.hosts import get_host_config, DesktopConfig

logger = logging.getLogger(__name__)


def d_setup_os_core(packages: list[str], hostname: HostName) -> None:
    """Install base system via pacstrap with host-specific pacman configuration."""
    _copy_package_configs(hostname)
    # Clear boot partition to avoid file conflicts from previous installs
    run_cmd(f"rm -rf {BUILD_ROOT}/boot/*")
    # Use yes to automatically accept default choices (1) for provider selection prompts
    run_cmd(f"yes 1 | pacstrap -C {BUILD_ROOT}/etc/pacman.conf {BUILD_ROOT} {' '.join(packages)}")
    # Filter genfstab to only include core mounts (/, /persist, /boot)
    # During build, bind mounts exist from /persist/path to /path for persisting dirs.
    # genfstab misreports these as btrfs subvolume mounts (subvol=@persist) instead of bind mounts.
    # If included in fstab, they'd mount the entire @persist subvolume to each path.
    # The mount-persisting-dirs.sh service handles these correctly as bind mounts at runtime.
    run_cmd(
        f"genfstab -U {BUILD_ROOT} | "
        f"awk 'NF==0 || /^#/ || $2==\"/\" || $2==\"/persist\" || $2==\"/boot\"' "
        f">> {BUILD_ROOT}/etc/fstab"
    )
    # Fix subvolume reference: fstab generated with @build, but root should use @ after snapshot
    run_cmd(f"sed -i 's/subvol=@build/subvol=@/g' {BUILD_ROOT}/etc/fstab")


def _copy_package_configs(hostname: HostName) -> None:
    """Copy package manager configs to the build target."""
    run_cmd(f"mkdir -p {BUILD_ROOT}/etc/pacman.d")
    run_cmd(f"mkdir -p {BUILD_ROOT}/usr/share/pacman/keyrings")

    # Mirrorlists for CachyOS and Arch
    run_cmd(f"cp /etc/pacman.d/cachyos* {BUILD_ROOT}/etc/pacman.d/")
    run_cmd(f"cp /etc/pacman.d/mirrorlist {BUILD_ROOT}/etc/pacman.d/")

    # Keyrings for package signature verification
    run_cmd(f"cp /usr/share/pacman/keyrings/cachyos* {BUILD_ROOT}/usr/share/pacman/keyrings/")
    run_cmd(f"cp -a /etc/pacman.d/gnupg {BUILD_ROOT}/etc/pacman.d/")

    # DNS resolution
    run_cmd(f"cp /etc/resolv.conf {BUILD_ROOT}/etc/resolv.conf")

    # Generate and write pacman.conf
    pacman_conf = _generate_pacman_conf(hostname)
    write_file(build_path("/etc/pacman.conf"), pacman_conf)
    logger.info(f"Generated pacman.conf for {hostname}")


def _generate_pacman_conf(hostname: HostName) -> str:
    """Generate pacman.conf with correct CachyOS repo order for the host."""
    host = get_host_config(hostname)

    # Desktop (Zen 4): znver4 > v4 > v3 > generic > Arch
    # Other hosts: v3 > generic > Arch
    desktop_only = ""
    if isinstance(host, DesktopConfig):
        desktop_only = """
# CachyOS Zen 4 optimized repos
[cachyos-znver4]
Include = /etc/pacman.d/cachyos-v4-mirrorlist

[cachyos-core-znver4]
Include = /etc/pacman.d/cachyos-v4-mirrorlist

[cachyos-extra-znver4]
Include = /etc/pacman.d/cachyos-v4-mirrorlist

# CachyOS v4 fallback repos
[cachyos-v4]
Include = /etc/pacman.d/cachyos-v4-mirrorlist

[cachyos-core-v4]
Include = /etc/pacman.d/cachyos-v4-mirrorlist

[cachyos-extra-v4]
Include = /etc/pacman.d/cachyos-v4-mirrorlist
"""

    return f"""#
# /etc/pacman.conf
#

[options]
HoldPkg     = pacman glibc
Architecture = auto
Color
ILoveCandy
VerbosePkgLists
DisableDownloadTimeout
ParallelDownloads = 10
DownloadUser = alpm
SigLevel    = Required DatabaseOptional
LocalFileSigLevel = Optional
{desktop_only}
# CachyOS v3 repos (all hosts)
[cachyos-v3]
Include = /etc/pacman.d/cachyos-v3-mirrorlist

[cachyos-core-v3]
Include = /etc/pacman.d/cachyos-v3-mirrorlist

[cachyos-extra-v3]
Include = /etc/pacman.d/cachyos-v3-mirrorlist

# CachyOS generic fallback
[cachyos]
Include = /etc/pacman.d/cachyos-mirrorlist

# Arch repos
[core]
Include = /etc/pacman.d/mirrorlist

[extra]
Include = /etc/pacman.d/mirrorlist

[multilib]
Include = /etc/pacman.d/mirrorlist
"""
