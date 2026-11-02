import step.da_bootstrap_cachyos as bootstrap
import step.db_detect_cachyos as detection
import step.dc_generate_pacman_conf as pacman
import step.dd_copy_package_configs as package_configs
from util.keyserver import configure_gpg_keyserver
from util.shell import BUILD_ROOT, build_path, run_cmd, write_file, HostName

CachyosRepoTier = detection.CachyosRepoTier
_CACHYOS_BOOTSTRAP_CONFIG = bootstrap._CACHYOS_BOOTSTRAP_CONFIG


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


def _copy_package_configs(hostname: HostName) -> None:
    """Forward package configuration setup to its dedicated child module."""
    package_configs._copy_package_configs(
        hostname,
        build_root=BUILD_ROOT,
        build_path_fn=build_path,
        run_cmd_fn=run_cmd,
        write_file_fn=write_file,
        bootstrap_fn=_bootstrap_cachyos_packages,
        generate_pacman_conf_fn=_generate_pacman_conf,
    )


def _bootstrap_cachyos_packages() -> None:
    """Forward CachyOS bootstrap while keeping this module's test seam."""
    bootstrap._bootstrap_cachyos_packages(
        run_cmd_fn=run_cmd,
        configure_gpg_keyserver_fn=configure_gpg_keyserver,
    )


def _select_cachyos_repo_tier(
    native_target: str | None,
    loader_output: str,
) -> CachyosRepoTier:
    """Forward CPU tier selection while keeping the old helper API."""
    return detection._select_cachyos_repo_tier(native_target, loader_output)


def _generate_pacman_conf(
    hostname: HostName,
    repo_tier: CachyosRepoTier | None = None,
) -> str:
    """Forward pacman.conf generation while keeping the old helper API."""
    return pacman._generate_pacman_conf(
        hostname,
        repo_tier=repo_tier,
        detect_repo_tier_fn=detection._detect_cachyos_repo_tier,
    )
