from utils.shell import run_cmd, chroot, chroot_user, BUILD_ROOT


def h_install_packages(extra_packages: list[str], username: str) -> None:
    """Install extra packages via paru (AUR helper)."""
    _mount_cache_dirs(username)
    chroot(f"chown -R {username}:{username} /home/{username}")
    _paru_install(extra_packages, username)


def _mount_cache_dirs(username: str) -> None:
    """Bind mount paru and pip cache directories for persistence across rebuilds."""
    persist_paru = BUILD_ROOT / "persist/home" / username / ".cache/paru/clone"
    persist_pip = BUILD_ROOT / "persist/home" / username / ".cache/pip"
    build_paru = BUILD_ROOT / "home" / username / ".cache/paru/clone"
    build_pip = BUILD_ROOT / "home" / username / ".cache/pip"

    # Create directories
    for path in [persist_paru, persist_pip, build_paru, build_pip]:
        path.mkdir(parents=True, exist_ok=True)

    # Bind mount persist to build
    run_cmd(f"mount --bind {persist_paru} {build_paru}")
    run_cmd(f"mount --bind {persist_pip} {build_pip}")


def _paru_install(packages: list[str], username: str) -> None:
    """Install packages via paru."""
    # --ask 4 auto-accepts removing conflicting packages (e.g. iptables -> iptables-nft)
    packages_str = " ".join(packages)
    chroot_user(f"paru -S --noconfirm --ask 4 {packages_str}", username)
