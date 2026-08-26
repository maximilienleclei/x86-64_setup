import filecmp
import logging
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Literal
from step.kernel_policy import KernelMode
from util.shell import run_cmd, write_file, build_path, BUILD_ROOT, HostName
from util.keyserver import KEYSERVER_CANDIDATES, configure_gpg_keyserver

logger = logging.getLogger(__name__)

CachyosRepoTier = Literal["znver4", "v4", "v3", "generic"]

_CACHYOS_REPOSITORY_KEY = "F3B607488DB35A47"
_CACHYOS_BOOTSTRAP_PACKAGES = (
    "cachyos-keyring",
    "cachyos-mirrorlist",
    "cachyos-v3-mirrorlist",
    "cachyos-v4-mirrorlist",
    "pacman",
)
_CACHYOS_BOOTSTRAP_CONFIG = """[options]
Architecture = auto
SigLevel = Required DatabaseOptional
DisableDownloadTimeout
GPGDir = /etc/pacman.d/gnupg

[cachyos]
Server = https://mirror.cachyos.org/repo/$arch/$repo
"""

# CachyOS names the Zen 4/5 repository ``znver4``, but its packages use the
# x86_64_v4 package architecture. Keep the generic x86_64 architecture first
# so Arch packages remain valid in the same transaction.
_REPO_TIER_ARCHITECTURE: dict[CachyosRepoTier, str | None] = {
    "znver4": "x86_64_v4",
    "v4": "x86_64_v4",
    "v3": "x86_64_v3",
    "generic": None,
}

# A selected optimized tier takes precedence over the less specialized tiers;
# the generic CachyOS and Arch repositories are appended below as fallbacks.
_REPO_TIER_PREFERENCE: dict[CachyosRepoTier, tuple[CachyosRepoTier, ...]] = {
    "znver4": ("znver4", "v4", "v3"),
    "v4": ("v4", "v3"),
    "v3": ("v3",),
    "generic": (),
}

_REPO_TIER_MIRRORLIST = {
    "znver4": "cachyos-v4-mirrorlist",
    "v4": "cachyos-v4-mirrorlist",
    "v3": "cachyos-v3-mirrorlist",
}

_REPO_TIER_LABEL = {
    "znver4": "CachyOS Zen 4/5 optimized repos",
    "v4": "CachyOS x86-64-v4 fallback repos",
    "v3": "CachyOS x86-64-v3 fallback repos",
}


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
    # AUR builds run pacman as the unprivileged user for dependency and
    # repository checks before sudo performs the package installation. Keep
    # the keyring root-owned and non-writable, but expose its public data so
    # those checks can verify repository signatures without trying to import
    # an already-present key into an inaccessible keyring.
    run_cmd(f"chmod 755 {BUILD_ROOT}/etc/pacman.d/gnupg")
    run_cmd(
        f"find {BUILD_ROOT}/etc/pacman.d/gnupg -maxdepth 1 -type f "
        "\\( -name 'pubring.gpg' -o -name 'pubring.kbx' -o -name 'trustdb.gpg' "
        "-o -name 'gpg.conf' -o -name 'dirmngr.conf' -o -name 'gpg-agent.conf' \\) "
        "-exec chmod a+r {} +"
    )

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
    key_result = None
    pacman_gpg_dir = Path("/etc/pacman.d/gnupg")
    for attempt, keyserver in enumerate(KEYSERVER_CANDIDATES, start=1):
        configure_gpg_keyserver(pacman_gpg_dir, keyserver)
        run_cmd(
            "gpgconf --homedir /etc/pacman.d/gnupg --kill dirmngr "
            ">/dev/null 2>&1 || true"
        )
        key_result = run_cmd(
            "pacman-key --recv-keys "
            f"{_CACHYOS_REPOSITORY_KEY} --keyserver {keyserver}",
            exit_on_non_zero_returncode=False,
        )
        key_returncode = getattr(key_result, "returncode", 0)
        if not isinstance(key_returncode, int):
            key_returncode = 0
        if key_returncode == 0:
            break
        if attempt < len(KEYSERVER_CANDIDATES):
            logger.warning(
                "Could not retrieve the CachyOS signing key from %s; trying "
                "the next OpenPGP keyserver",
                keyserver,
            )
    if key_result is None or key_returncode != 0:
        raise SystemExit((key_returncode if key_result else 1) or 1)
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
            f"pacman --config {config_path} -Sy --noconfirm --needed "
            f"--overwrite '/usr/share/pacman/keyrings/*' {packages}"
        )
        run_cmd("pacman-key --populate archlinux cachyos")
    finally:
        if config_path is not None:
            config_path.unlink(missing_ok=True)


def _command_output(command: list[str]) -> str:
    """Return a command's stdout without making CPU detection fatal."""
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            check=False,
            text=True,
        )
    except OSError:
        return ""
    return result.stdout


def _native_cpu_target() -> str | None:
    """Return GCC's native CPU target when GCC is available."""
    output = _command_output(["gcc", "-march=native", "-Q", "--help=target"])
    match = re.search(r"^\s+-march=\s+(\S+)\s*$", output, re.MULTILINE)
    return match.group(1) if match else None


def _select_cachyos_repo_tier(
    native_target: str | None,
    loader_output: str,
) -> CachyosRepoTier:
    """Map CPU capability output to CachyOS's repository tier names."""
    if native_target in {"znver4", "znver5"}:
        # CachyOS currently publishes Zen 5 packages in the znver4 repo.
        return "znver4"

    for feature, tier in (("x86-64-v4", "v4"), ("x86-64-v3", "v3")):
        supported = re.search(
            rf"^\s*{re.escape(feature)}\s+\(supported,\s*searched\)",
            loader_output,
            re.MULTILINE,
        )
        if supported:
            return tier  # type: ignore[return-value]

    return "generic"


def _detect_cachyos_repo_tier() -> CachyosRepoTier:
    """Detect the best CachyOS tier, with a safe generic fallback."""
    loader_output = _command_output(["/lib/ld-linux-x86-64.so.2", "--help"])
    tier = _select_cachyos_repo_tier(_native_cpu_target(), loader_output)
    logger.info(f"Selected CachyOS repository tier: {tier}")
    return tier


def _optimized_repo_blocks(repo_tier: CachyosRepoTier) -> str:
    """Render optimized repositories in descending preference order."""
    blocks = []
    for tier in _REPO_TIER_PREFERENCE[repo_tier]:
        mirrorlist = _REPO_TIER_MIRRORLIST[tier]
        arch_variable = "$arch_v4" if tier in ("znver4", "v4") else "$arch_v3"
        blocks.append(
            f"""# {_REPO_TIER_LABEL[tier]}
[cachyos-{tier}]
Server = https://mirror.cachyos.org/repo/{arch_variable}/$repo
Include = /etc/pacman.d/{mirrorlist}

[cachyos-core-{tier}]
Server = https://mirror.cachyos.org/repo/{arch_variable}/$repo
Include = /etc/pacman.d/{mirrorlist}

[cachyos-extra-{tier}]
Server = https://mirror.cachyos.org/repo/{arch_variable}/$repo
Include = /etc/pacman.d/{mirrorlist}
"""
        )
    return "\n".join(blocks)


def _generate_pacman_conf(
    hostname: HostName,
    repo_tier: CachyosRepoTier | None = None,
) -> str:
    """Generate pacman.conf with CPU-appropriate CachyOS repo ordering."""
    selected_tier = repo_tier or _detect_cachyos_repo_tier()
    preferred_tiers = _REPO_TIER_PREFERENCE[selected_tier]
    architectures = ["x86_64"]
    for tier in preferred_tiers:
        architecture = _REPO_TIER_ARCHITECTURE[tier]
        if architecture and architecture not in architectures:
            architectures.append(architecture)

    logger.info(
        f"Using CachyOS {selected_tier} preference for {hostname}: "
        f"{' > '.join((*preferred_tiers, 'generic', 'Arch'))}"
    )
    optimized_repos = _optimized_repo_blocks(selected_tier)

    return f"""#
# /etc/pacman.conf
#

[options]
HoldPkg     = pacman glibc
Architecture = {' '.join(architectures)}
Color
ILoveCandy
VerbosePkgLists
DisableDownloadTimeout
ParallelDownloads = 10
DownloadUser = alpm
SigLevel    = Required DatabaseOptional
LocalFileSigLevel = Optional
{optimized_repos}

# CachyOS generic fallback
[cachyos]
Server = https://mirror.cachyos.org/repo/$arch/$repo
Include = /etc/pacman.d/cachyos-mirrorlist

# Arch repos
[core]
Include = /etc/pacman.d/mirrorlist

[extra]
Include = /etc/pacman.d/mirrorlist

[multilib]
Include = /etc/pacman.d/mirrorlist
"""
