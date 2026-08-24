import filecmp
import logging
import tempfile
from pathlib import Path
from step.kernel_policy import KernelMode
from util.shell import run_cmd, write_file, build_path, BUILD_ROOT, HostName

logger = logging.getLogger(__name__)

_CACHYOS_REPOSITORY_KEY = "F3B607488DB35A47"
_CACHYOS_BOOTSTRAP_PACKAGES = (
    "cachyos-keyring",
    "cachyos-mirrorlist",
    "cachyos-v3-mirrorlist",
    "cachyos-v4-mirrorlist",
)
_CACHYOS_BOOTSTRAP_CONFIG = """[options]
Architecture = auto
SigLevel = Required DatabaseOptional
DisableDownloadTimeout
GPGDir = /etc/pacman.d/gnupg

[cachyos]
Server = https://mirror.cachyos.org/repo/$arch/$repo
"""


def d_setup_os_core(
    packages: list[str],
    hostname: HostName,
    kernel_mode: KernelMode = "normal",
) -> None:
    """Install base system via pacstrap with host-specific pacman configuration."""
    _copy_package_configs(hostname)
    # Keep the loader entries and retained artifact directories on the ESP,
    # but remove package-owned kernel filenames before pacstrap. @build is a
    # fresh subvolume, so pacman would otherwise treat the old ESP files as
    # unowned file conflicts. preserve_active_kernel() has already preserved
    # the managed entries when an update needs them as a fallback.
    run_cmd(
        f"find {BUILD_ROOT}/boot -maxdepth 1 -type f "
        "\\( -name 'vmlinuz-*' -o -name 'initramfs-*.img' -o -name '*-ucode.img' \\) "
        "-delete"
    )
    # Use yes to automatically accept default choices (1) for provider selection prompts
    run_cmd(f"yes 1 | pacstrap -C {BUILD_ROOT}/etc/pacman.conf {BUILD_ROOT} {' '.join(packages)}")
    if kernel_mode == "usb":
        _use_live_usb_kernel(
            kernel=next(
                pkg.removeprefix("linux-")
                for pkg in packages
                if pkg.startswith("linux-cachyos")
            ),
            # The MacBook battery DKMS stack must be built against the exact
            # kernel image and headers.  A different live-USB image with the
            # same release string is not a safe replacement.
            allow_version_mismatch=hostname != "macbook",
        )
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


def _use_live_usb_kernel(
    kernel: str,
    allow_version_mismatch: bool = False,
    live_modules_root: Path | None = None,
    build_root: Path = BUILD_ROOT,
) -> None:
    """Replace the repo-installed kernel with the live USB's kernel when safe.

    A MacBook cannot use a different live-USB image with repository headers:
    the applesmc-next DKMS modules would be built for a different kernel ABI.
    Callers that explicitly allow that transition are responsible for hosts
    without this DKMS requirement.
    """
    # Find the kernel version dirs by matching the kernel name
    live_root = live_modules_root or Path("/usr/lib/modules")
    live_modules = sorted(live_root.glob(f"*-{kernel}"))
    build_modules = sorted((build_root / "usr/lib/modules").glob(f"*-{kernel}"))

    if not live_modules:
        raise RuntimeError(
            f"No live USB {kernel} kernel found; --usb_kernel requires the live kernel"
        )

    if not build_modules:
        raise RuntimeError(f"Could not find {kernel} modules in build target")

    live_dir = Path(live_modules[0])
    build_dir = Path(build_modules[0])

    live_version = live_dir.name
    build_version = build_dir.name
    live_kernel = live_dir / "vmlinuz"
    build_kernel = build_root / "boot" / f"vmlinuz-linux-{kernel}"

    if live_version != build_version and not allow_version_mismatch:
        logger.warning(
            f"Live USB kernel {live_version} differs from repository kernel "
            f"{build_version}; keeping the repository kernel"
        )
        return

    if not live_kernel.is_file() or not build_kernel.is_file():
        logger.warning(
            f"Kernel image is missing for {build_version}; keeping the repository kernel"
        )
        return

    # Repositories can rebuild a kernel without changing its package version.
    # Compare the actual image so a known-good live-USB build is not skipped
    # merely because both module directories have the same version name.
    if live_version == build_version and filecmp.cmp(
        live_kernel, build_kernel, shallow=False
    ):
        logger.info(f"Live USB kernel binary already matches ({live_version}), no replacement needed")
        return

    if not allow_version_mismatch:
        logger.warning(
            "Live USB kernel %s has a different binary from repository kernel %s; "
            "keeping the repository kernel because DKMS modules require matching headers",
            live_version,
            build_version,
        )
        return

    logger.info(
        f"Replacing repo kernel {build_version} with live USB kernel "
        f"{live_version} (kernel binary differs)"
    )

    # Replace runtime kernel modules. Do not copy header-owned directories from
    # the live environment: pacman installs build/ and vdso/ through
    # linux-cachyos-lts-headers, so copying them first creates unowned-file
    # conflicts when the headers package is installed later in the build.
    target_dir = build_dir
    if live_version != build_version:
        target_dir = build_root / "usr/lib/modules" / live_version
        run_cmd(f"rm -rf {build_dir}")
        logger.warning(
            f"Using live USB kernel version {live_version} instead of repository "
            f"version {build_version}; matching repository headers are not available"
        )
    run_cmd(f"rm -rf {target_dir}")
    run_cmd(f"mkdir -p {target_dir}")
    run_cmd(
        f"find {live_dir} -mindepth 1 -maxdepth 1 "
        f"! -name build ! -name source ! -name vdso "
        f"-exec cp -a -- {{}} {target_dir}/ \\;"
    )

    # Replace vmlinuz on the boot partition (boot files use linux- prefix)
    run_cmd(f"cp {live_kernel} {build_kernel}")


def _copy_package_configs(hostname: HostName) -> None:
    """Bootstrap and copy package manager configs to the build target."""
    _bootstrap_cachyos_packages()
    run_cmd(f"mkdir -p {BUILD_ROOT}/etc/pacman.d")
    run_cmd(f"mkdir -p {BUILD_ROOT}/usr/share/pacman/keyrings")

    # The CachyOS files now come from verified packages downloaded during this
    # install, rather than from the distribution used to boot the live USB.
    # The Arch mirrorlist still comes from the live environment because it is
    # supplied by the Arch ISO and is not host-specific.
    run_cmd(f"cp /etc/pacman.d/cachyos* {BUILD_ROOT}/etc/pacman.d/")
    run_cmd(f"cp /etc/pacman.d/mirrorlist {BUILD_ROOT}/etc/pacman.d/")

    # Keyrings for package signature verification. The bootstrap populates the
    # live keyring with both Arch and CachyOS keys before this copy.
    run_cmd(f"cp /usr/share/pacman/keyrings/cachyos* {BUILD_ROOT}/usr/share/pacman/keyrings/")
    run_cmd(f"cp -a /etc/pacman.d/gnupg {BUILD_ROOT}/etc/pacman.d/")

    # DNS resolution
    run_cmd(f"cp /etc/resolv.conf {BUILD_ROOT}/etc/resolv.conf")

    # Generate and write pacman.conf
    pacman_conf = _generate_pacman_conf(hostname)
    write_file(build_path("/etc/pacman.conf"), pacman_conf)
    logger.info(f"Generated pacman.conf for {hostname}")


def _bootstrap_cachyos_packages() -> None:
    """Download and verify CachyOS repository bootstrap packages online."""
    logger.info("Bootstrapping CachyOS repository metadata from the official mirror")
    run_cmd("pacman-key --init")
    run_cmd(
        "pacman-key --recv-keys "
        f"{_CACHYOS_REPOSITORY_KEY} --keyserver keyserver.ubuntu.com"
    )
    run_cmd(f"pacman-key --lsign-key {_CACHYOS_REPOSITORY_KEY}")

    config_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            prefix="arch-setup-cachyos-",
            suffix=".conf",
            delete=False,
        ) as config_file:
            config_file.write(_CACHYOS_BOOTSTRAP_CONFIG)
            config_path = Path(config_file.name)

        packages = " ".join(_CACHYOS_BOOTSTRAP_PACKAGES)
        run_cmd(
            f"pacman --config {config_path} -Sy --noconfirm --needed {packages}"
        )
        run_cmd("pacman-key --populate archlinux cachyos")
    finally:
        if config_path is not None:
            config_path.unlink(missing_ok=True)


def _generate_pacman_conf(hostname: HostName) -> str:
    """Generate pacman.conf with correct CachyOS repo order for the host."""
    # Desktop (Zen 4): znver4 > v4 > v3 > generic > Arch
    # Other hosts: v3 > generic > Arch
    desktop_only = ""
    if hostname == "desktop":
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
