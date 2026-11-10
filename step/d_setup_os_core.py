"""Install the base system with pacstrap.

* ``da`` downloads and verifies the CachyOS keyring/mirrorlists on the live system
* ``db`` picks the CachyOS repository tier for this CPU
* ``dc`` renders the target's /etc/pacman.conf
* ``dd`` copies package-manager configuration into the build root
"""

from step.dd_copy_package_configs import _copy_package_configs
from util.shell import BUILD_ROOT, run_cmd, HostName


def d_setup_os_core(packages: list[str], hostname: HostName) -> None:
    """Install base system via pacstrap with host-specific pacman configuration."""
    if (BUILD_ROOT / "boot").is_mount():
        raise RuntimeError("Refusing to build with a mounted /boot; the live ESP must stay untouched")
    _copy_package_configs(hostname)
    # /boot is staged in the fresh @build; never clear the working ESP.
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
    # Fix subvolume reference: genfstab emits `subvol=/@build`, but root must
    # use @ after the build snapshot is promoted and @build is deleted.
    # Keep the second form for compatibility with fstab output without the
    # leading slash.
    run_cmd(
        f"sed -i 's#subvol=/@build#subvol=/@#g; s#subvol=@build#subvol=@#g' "
        f"{BUILD_ROOT}/etc/fstab"
    )

