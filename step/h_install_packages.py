import logging
import shutil
from pathlib import Path

from util.shell import run_cmd, chroot, chroot_user, write_file, build_path, BUILD_ROOT
from util.keyserver import KEYSERVER_CANDIDATES, configure_gpg_keyserver
from step.ha_azahar_cache import install_azahar, AZAHAR_PACKAGES
from step.hb_aur_cache import install_with_cache


logger = logging.getLogger(__name__)

# Proton can require an app update before Arch's stable repository has moved
# the package out of testing. Keep the fallback targeted to this package stack
# and stop using it once the stable package reaches the supported release.
_PROTON_VPN_MIN_VERSION = "4.17.1"
_PROTON_VPN_PACKAGES = (
    "proton-vpn-gtk-app",
    "proton-vpn-daemon",
    "python-proton-core",
    "python-proton-keyring-linux",
    "python-proton-vpn-api-core",
)

_AUR_GPG_HOME = "/var/tmp/arch-setup-aur-gnupg"
_KEYSERVER_FAILURE_MARKERS = (
    "gpg: keyserver",
    "keyserver receive failed",
    "keyserver refresh failed",
    "dirmngr",
    "unknown public key",
    "no public key",
    "pgp signature",
    "unknown trust",
)
_QCA_PACKAGE_SOURCE = Path(__file__).resolve().parent.parent / "package/qca-qt6"
_QCA_PACKAGE_TARGET = "/var/tmp/arch-setup-qca-qt6"
_QCA_COMPATIBILITY_VERSION = "2.3.10-8.1"
_PLASMA_NM_PACKAGE_SOURCE = Path(__file__).resolve().parent.parent / "package/plasma-nm"
_PLASMA_NM_ASSET_TARGET = "/usr/share/arch-setup/plasma-nm"
_PLASMA_NM_HELPER_TARGET = "/usr/local/sbin/arch-setup-patch-plasma-nm"
_PLASMA_NM_HOOK_TARGET = "/etc/pacman.d/hooks/90-arch-setup-plasma-nm.hook"
_KIO_PACKAGE_SOURCE = Path(__file__).resolve().parent.parent / "package/kio"
_KIO_ASSET_TARGET = "/usr/share/arch-setup/kio"
_KIO_HELPER_TARGET = "/usr/local/sbin/arch-setup-patch-kio"
_KIO_HOOK_TARGET = "/etc/pacman.d/hooks/90-arch-setup-kio.hook"
_KDEPLASMA_ADDONS_PACKAGE_SOURCE = (
    Path(__file__).resolve().parent.parent / "package/kdeplasma-addons"
)
_KDEPLASMA_ADDONS_ASSET_TARGET = "/usr/share/arch-setup/kdeplasma-addons"
_KDEPLASMA_ADDONS_HELPER_TARGET = (
    "/usr/local/sbin/arch-setup-patch-kdeplasma-addons"
)
_KDEPLASMA_ADDONS_HOOK_TARGET = (
    "/etc/pacman.d/hooks/90-arch-setup-kdeplasma-addons.hook"
)


def h_install_packages(extra_packages: list[str], username: str) -> None:
    """Install extra packages via paru (AUR helper)."""
    _mount_cache_dirs(username)
    chroot(f"mkdir -p /home/{username}/.local/state")
    chroot(
        f"chown -R {username}:{username} "
        f"/home/{username}/.cache/paru/clone "
        f"/home/{username}/.cache/pip "
        f"/home/{username}/.local/state"
    )
    azahar_requested = any(p in AZAHAR_PACKAGES for p in extra_packages)
    if azahar_requested:
        _install_azahar_build_toolchain()
    other_packages = [p for p in extra_packages if p not in AZAHAR_PACKAGES]
    if other_packages:
        _paru_install(other_packages, username)
    if azahar_requested:
        install_azahar(username, _paru_install)
    _install_supported_protonvpn_stack()
    _install_qca_openssl_compatibility_package(username)
    _install_plasma_nm_killswitch_fix(username)
    _install_kio_capacity_bar_fix(username)
    _install_kdeplasma_addons_envcan_fix(username)


def _install_azahar_build_toolchain() -> None:
    """Keep Arch's Rust compiler paired with its matching LLVM runtime.

    Optimized CachyOS repositories take precedence globally, but Arch's Rust
    package can fail at startup when it loads a same-version CachyOS LLVM build
    with different symbol versioning. Force the matching repository pair before
    Cubeb compiles its Rust PulseAudio backend, then fail early if it is broken.
    """
    chroot("pacman -S --noconfirm extra/llvm-libs extra/rust")
    chroot("rustc --version")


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
    install_with_cache(packages, username, _paru_install_uncached)


def _paru_install_uncached(packages: list[str], username: str) -> None:
    """Install packages via paru with resilient, verified key retrieval."""
    # --ask 4 auto-accepts removing conflicting packages (e.g. iptables -> iptables-nft)
    packages_str = " ".join(packages)
    gpg_home = build_path(_AUR_GPG_HOME)
    gpg_home.mkdir(parents=True, exist_ok=True)
    gpg_home.chmod(0o700)

    last_returncode = 1
    for attempt, keyserver in enumerate(KEYSERVER_CANDIDATES, start=1):
        configure_gpg_keyserver(gpg_home, keyserver)
        chroot(f"chown -R {username}:{username} {_AUR_GPG_HOME}")
        # Force a fresh dirmngr so a failed connection is not reused on the
        # next attempt. Signature checks remain enabled in the config above.
        chroot_user(
            f"GNUPGHOME={_AUR_GPG_HOME} gpgconf --kill dirmngr >/dev/null 2>&1 || true",
            username,
        )
        result = chroot_user(
            f"GNUPGHOME={_AUR_GPG_HOME} paru -S --noconfirm --ask 4 {packages_str}",
            username,
            exit_on_non_zero_returncode=False,
        )
        last_returncode = result.returncode
        if last_returncode == 0:
            return

        if (
            attempt >= len(KEYSERVER_CANDIDATES)
            or not _is_keyserver_failure(result)
        ):
            break

        if attempt < len(KEYSERVER_CANDIDATES):
            logger.warning(
                "paru failed while using %s; retrying AUR installation with "
                "another OpenPGP keyserver",
                keyserver,
            )

    raise SystemExit(last_returncode or 1)


def _is_keyserver_failure(result: object) -> bool:
    """Return whether failed paru output indicates key/signature retrieval.

    A package build or test failure is final.  Only retry when the captured
    output points to GnuPG/keyserver work, which is the failure mode the
    candidate-keyserver loop can actually repair.
    """
    output = getattr(result, "output", "")
    if not isinstance(output, str):
        return False
    normalized_output = output.lower()
    return any(marker in normalized_output for marker in _KEYSERVER_FAILURE_MARKERS)


def _install_supported_protonvpn_stack() -> None:
    """Use Arch extra-testing only while stable Proton VPN is too old.

    Proton occasionally makes an app version mandatory before Arch promotes
    its package from extra-testing. The normal package install remains the
    default; this narrowly scoped fallback upgrades Proton's coordinated
    Python/API packages from extra-testing when the stable app is below the
    currently supported release.
    """
    if _protonvpn_version_is_supported():
        return

    logger.warning(
        "Arch stable Proton VPN is older than %s; installing the coordinated "
        "package stack from extra-testing",
        _PROTON_VPN_MIN_VERSION,
    )

    testing_config_path = build_path("/etc/pacman-proton-testing.conf")
    pacman_config = build_path("/etc/pacman.conf").read_text()
    markers = (
        "# CachyOS v3 repos (all hosts)",
        "# CachyOS generic fallback",
    )
    marker = next(
        (candidate for candidate in markers if candidate in pacman_config),
        None,
    )
    if marker is None:
        raise RuntimeError("Could not locate the generated Arch repository section")

    testing_repo = (
        "# Temporary Proton VPN compatibility repository\n"
        "[extra-testing]\n"
        "Include = /etc/pacman.d/mirrorlist\n\n"
    )
    write_file(
        testing_config_path,
        pacman_config.replace(marker, testing_repo + marker, 1),
    )

    try:
        packages = " ".join(_PROTON_VPN_PACKAGES)
        chroot(
            "pacman --config /etc/pacman-proton-testing.conf "
            f"-Sy --noconfirm --needed {packages}"
        )
    finally:
        testing_config_path.unlink(missing_ok=True)


def _protonvpn_version_is_supported() -> bool:
    """Return whether the installed Proton VPN GUI meets the current minimum."""
    command = (
        "sh -c 'version=$(pacman -Q proton-vpn-gtk-app | cut -d\" \" -f2); "
        f"test \"$(vercmp \"$version\" \"{_PROTON_VPN_MIN_VERSION}\")\" -ge 0'"
    )
    result = chroot(command, exit_on_non_zero_returncode=False)
    return result.returncode == 0


def _install_qca_openssl_compatibility_package(username: str) -> None:
    """Build qca-qt6 with the OpenSSL 3 provider-ordering fix.

    KWallet's Secret Service daemon loads QCA's OpenSSL plugin during wallet
    startup. With OpenSSL 3.6, qca-qt6 2.3.10-8 can load the legacy provider
    without first retaining the default provider, which leaves cipher setup
    without an implementation and crashes ksecretd. The upstream fix is
    small and is kept as a source patch until the distribution package
    contains it.
    """
    if not _qca_compatibility_package_is_needed():
        return

    if not _QCA_PACKAGE_SOURCE.is_dir():
        raise RuntimeError(
            f"Missing local qca-qt6 package source: {_QCA_PACKAGE_SOURCE}"
        )

    package_target = build_path(_QCA_PACKAGE_TARGET)
    if package_target.exists():
        shutil.rmtree(package_target)
    shutil.copytree(_QCA_PACKAGE_SOURCE, package_target, dirs_exist_ok=True)
    try:
        chroot(f"chown -R {username}:{username} {_QCA_PACKAGE_TARGET}")
        chroot_user(
            f"cd {_QCA_PACKAGE_TARGET} && makepkg --cleanbuild --syncdeps --noconfirm",
            username,
        )
        chroot(
            "sh -c 'pacman -U --noconfirm "
            f"{_QCA_PACKAGE_TARGET}/qca-qt6-*.pkg.tar.zst'"
        )
    finally:
        shutil.rmtree(package_target, ignore_errors=True)


def _qca_compatibility_package_is_needed() -> bool:
    """Return whether qca-qt6 predates the locally patched package."""
    command = (
        "sh -c 'version=$(pacman -Q qca-qt6 2>/dev/null | cut -d\" \" -f2); "
        f"test -z \"$version\" || test \"$(vercmp \"$version\" "
        f'"{_QCA_COMPATIBILITY_VERSION}")\" -lt 0\''
    )
    result = chroot(command, exit_on_non_zero_returncode=False)
    return result.returncode == 0


def _install_plasma_nm_killswitch_fix(username: str) -> None:
    """Install and build the plasma-nm fix for Proton's dummy kill switch.

    Proton's standard Linux kill switch intentionally makes a dummy
    connection the NetworkManager primary connection. plasma-nm currently
    renders that device as disconnected even while Wi-Fi and the VPN are
    active. Keep the source patch and its upgrade hook in setup rather than
    maintaining a permanently forked distribution package.
    """
    _install_patched_package_cache()
    required_files = (
        "PKGBUILD.in",
        "arch-setup-patch-plasma-nm",
        "plasma-nm-ignore-dummy-killswitch.patch",
        "90-arch-setup-plasma-nm.hook",
    )
    if not _PLASMA_NM_PACKAGE_SOURCE.is_dir():
        raise RuntimeError(
            f"Missing local plasma-nm package source: {_PLASMA_NM_PACKAGE_SOURCE}"
        )
    missing_files = [
        name
        for name in required_files
        if not (_PLASMA_NM_PACKAGE_SOURCE / name).is_file()
    ]
    if missing_files:
        raise RuntimeError(
            "Missing plasma-nm patch assets: " + ", ".join(missing_files)
        )

    asset_target = build_path(_PLASMA_NM_ASSET_TARGET)
    asset_target.mkdir(parents=True, exist_ok=True)
    for name in ("PKGBUILD.in", "plasma-nm-ignore-dummy-killswitch.patch"):
        shutil.copy2(_PLASMA_NM_PACKAGE_SOURCE / name, asset_target / name)

    helper_target = build_path(_PLASMA_NM_HELPER_TARGET)
    helper_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        _PLASMA_NM_PACKAGE_SOURCE / "arch-setup-patch-plasma-nm",
        helper_target,
    )
    helper_target.chmod(0o755)

    hook_target = build_path(_PLASMA_NM_HOOK_TARGET)
    hook_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        _PLASMA_NM_PACKAGE_SOURCE / "90-arch-setup-plasma-nm.hook",
        hook_target,
    )

    write_file(
        build_path("/etc/arch-setup/plasma-nm.conf"),
        f"BUILD_USER={username}\n",
    )
    # The hook cannot install build dependencies while pacman is running, so
    # keep the one required build dependency installed explicitly now.
    chroot("pacman -S --needed --noconfirm extra-cmake-modules")
    chroot(f"{_PLASMA_NM_HELPER_TARGET} --initial")


def _install_kio_capacity_bar_fix(username: str) -> None:
    """Make Dolphin's capacity warning threshold follow normal bar behavior.

    KIO normally switches capacity bars between the active selection palette
    and the inactive-window palette, but changes to a warning color above 95%
    usage. Keep the small source patch and its package upgrade hook in setup
    so every capacity bar follows the normal state-dependent palette after
    upgrades. Restart the active KDE desktop portal after rebuilding so file
    chooser processes do not keep an old KIO library mapped in memory.
    """
    _install_patched_package_cache()
    required_files = (
        "PKGBUILD.in",
        "arch-setup-patch-kio",
        "kio-capacitybar-blue.patch",
        "90-arch-setup-kio.hook",
    )
    if not _KIO_PACKAGE_SOURCE.is_dir():
        raise RuntimeError(f"Missing local KIO package source: {_KIO_PACKAGE_SOURCE}")
    missing_files = [
        name
        for name in required_files
        if not (_KIO_PACKAGE_SOURCE / name).is_file()
    ]
    if missing_files:
        raise RuntimeError("Missing KIO patch assets: " + ", ".join(missing_files))

    asset_target = build_path(_KIO_ASSET_TARGET)
    asset_target.mkdir(parents=True, exist_ok=True)
    for name in ("PKGBUILD.in", "kio-capacitybar-blue.patch"):
        shutil.copy2(_KIO_PACKAGE_SOURCE / name, asset_target / name)

    helper_target = build_path(_KIO_HELPER_TARGET)
    helper_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(_KIO_PACKAGE_SOURCE / "arch-setup-patch-kio", helper_target)
    helper_target.chmod(0o755)

    hook_target = build_path(_KIO_HOOK_TARGET)
    hook_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(_KIO_PACKAGE_SOURCE / "90-arch-setup-kio.hook", hook_target)

    write_file(
        build_path("/etc/arch-setup/kio.conf"),
        f"BUILD_USER={username}\n",
    )
    # The hook cannot install build dependencies while pacman is running, so
    # keep the KIO build dependencies installed explicitly now.
    chroot(
        "pacman -S --needed --noconfirm "
        "doxygen extra-cmake-modules kdoctools qt6-tools"
    )
    chroot(f"{_KIO_HELPER_TARGET} --initial")


def _install_kdeplasma_addons_envcan_fix(username: str) -> None:
    """Keep the Environment Canada weather ion from taking down plasmashell.

    The upstream ion can index beyond the list of published hour directories
    during Environment Canada's report publication window. Keep the small
    bounds check and exception boundary in setup so package upgrades retain
    the guard and the running shell is restarted after a rebuild.
    """
    _install_patched_package_cache()
    required_files = (
        "PKGBUILD.in",
        "arch-setup-patch-kdeplasma-addons",
        "envcan-weather-crash-guard.patch",
        "90-arch-setup-kdeplasma-addons.hook",
    )
    if not _KDEPLASMA_ADDONS_PACKAGE_SOURCE.is_dir():
        raise RuntimeError(
            "Missing local kdeplasma-addons package source: "
            f"{_KDEPLASMA_ADDONS_PACKAGE_SOURCE}"
        )
    missing_files = [
        name
        for name in required_files
        if not (_KDEPLASMA_ADDONS_PACKAGE_SOURCE / name).is_file()
    ]
    if missing_files:
        raise RuntimeError(
            "Missing kdeplasma-addons patch assets: " + ", ".join(missing_files)
        )

    asset_target = build_path(_KDEPLASMA_ADDONS_ASSET_TARGET)
    asset_target.mkdir(parents=True, exist_ok=True)
    for name in ("PKGBUILD.in", "envcan-weather-crash-guard.patch"):
        shutil.copy2(_KDEPLASMA_ADDONS_PACKAGE_SOURCE / name, asset_target / name)

    helper_target = build_path(_KDEPLASMA_ADDONS_HELPER_TARGET)
    helper_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        _KDEPLASMA_ADDONS_PACKAGE_SOURCE / "arch-setup-patch-kdeplasma-addons",
        helper_target,
    )
    helper_target.chmod(0o755)

    hook_target = build_path(_KDEPLASMA_ADDONS_HOOK_TARGET)
    hook_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        _KDEPLASMA_ADDONS_PACKAGE_SOURCE / "90-arch-setup-kdeplasma-addons.hook",
        hook_target,
    )

    write_file(
        build_path("/etc/arch-setup/kdeplasma-addons.conf"),
        f"BUILD_USER={username}\n",
    )
    # The hook cannot install build dependencies while pacman is running, so
    # keep the kdeplasma-addons build dependencies installed explicitly now.
    chroot(
        "pacman -S --needed --noconfirm "
        "corrosion extra-cmake-modules networkmanager-qt qt6-webengine"
    )
    chroot(f"{_KDEPLASMA_ADDONS_HELPER_TARGET} --initial")


def _install_patched_package_cache() -> None:
    """Share cache helpers; archives live under the persistent pacman cache."""
    source = Path(__file__).resolve().parent.parent / "package/patched-cache.sh"
    chroot("pacman -S --needed --noconfirm pacman-contrib")
    write_file(build_path("/usr/share/arch-setup/patched-cache.sh"), source.read_text())
