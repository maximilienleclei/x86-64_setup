import logging
import shutil
from dataclasses import dataclass

from util.shell import (
    CommandError, run_cmd, chroot, chroot_user, copy_project_file, write_file,
    build_path, BUILD_ROOT, PROJECT_ROOT,
)
from util.keyserver import KEYSERVER_CANDIDATES, configure_gpg_keyserver
from step.ha_azahar_cache import install_azahar, AZAHAR_PACKAGES
from step.hb_aur_cache import install_with_cache
from step.hc_proton_drive import PROTON_DRIVE_PACKAGE, install_proton_drive
from step.hd_retroarch_cores import install_retroarch_cores
from util.local_package import RECIPES, fingerprint, install_local_package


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

_AUR_GPG_HOME = "/var/tmp/x86-64-setup-aur-gnupg"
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
_QCA_PACKAGE_SOURCE = PROJECT_ROOT / "package/qca-qt6"
_QCA_PACKAGE_TARGET = "/var/tmp/x86-64-setup-qca-qt6"
_QCA_COMPATIBILITY_VERSION = "2.3.10-8.1"
_PATCHED_PACKAGE_ROOT = PROJECT_ROOT / "package"


@dataclass(frozen=True)
class PatchedPackage:
    """A repository package that is rebuilt locally with one source patch.

    ``package/<name>/`` must contain ``PKGBUILD.in``, the patch,
    ``x86-64-setup-patch-<name>`` (rebuilds and installs the package) and
    ``90-x86-64-setup-<name>.hook`` (re-runs the helper after each upgrade).
    """

    name: str
    patch: str
    #: Installed now, because the pacman hook cannot install build
    #: dependencies while pacman itself is running.
    build_dependencies: tuple[str, ...]


_PATCHED_PACKAGES = (
    # Proton's standard Linux kill switch intentionally makes a dummy
    # connection the NetworkManager primary connection. plasma-nm renders
    # that device as disconnected even while Wi-Fi and the VPN are active.
    PatchedPackage(
        "plasma-nm",
        "plasma-nm-ignore-dummy-killswitch.patch",
        ("extra-cmake-modules",),
    ),
    # KIO switches Dolphin's capacity bars to a warning colour above 95%
    # usage; the patch keeps the normal state-dependent palette. The helper
    # restarts the KDE desktop portal so file choosers do not keep an old
    # KIO library mapped in memory.
    # KRDP's tray icon (the remote screens' server, step/nb_setup_app_services.py)
    # only says the server runs and offers Quit; it does nothing when clicked,
    # and Plasma can only move it into the tray's overflow, not hide it. The
    # patch leaves it out; System Settings' Remote Desktop page stops the server.
    PatchedPackage(
        "krdp",
        "krdp-no-tray-icon.patch",
        ("extra-cmake-modules", "plasma-wayland-protocols"),
    ),
    PatchedPackage(
        "kio",
        "kio-capacitybar-blue.patch",
        ("doxygen", "extra-cmake-modules", "kdoctools", "qt6-tools"),
    ),
    # Guards Environment Canada's directory parsing, retries failed forecast
    # and wallpaper downloads with bounded backoff, and retains the last
    # successful data across network outages.
    PatchedPackage(
        "kdeplasma-addons",
        "envcan-weather-crash-guard.patch",
        ("corrosion", "extra-cmake-modules", "networkmanager-qt", "qt6-webengine"),
    ),
    # KWin crashes at startup when a drawing tablet's pen sends events while
    # the input backend is being added, before the workspace exists
    # (Workspace::activeOutput() on a null workspace). The crash loop ends the
    # session and SDDM falls back to its login screen. The patch skips the
    # pen position until the workspace exists; the tablet handlers ignore
    # those early events anyway. The new build is used from the next login.
    PatchedPackage(
        "kwin",
        "kwin-tablet-startup-crash.patch",
        (
            "extra-cmake-modules",
            "kdoctools",
            "krunner",
            "plasma-wayland-protocols",
            "python",
            "vulkan-headers",
            "wayland-protocols",
            "xorg-xwayland",
        ),
    ),
)


def h_install_packages(
    extra_packages: list[str], username: str, retroarch_cores: list[str] | None = None,
) -> None:
    """Install extra packages via paru (AUR helper), then RetroArch's cores."""
    _install_makepkg_download_retry()
    _mount_cache_dirs(username)
    chroot(f"mkdir -p /home/{username}/.local/state")
    chroot(
        f"chown -R {username}:{username} "
        f"/home/{username}/.cache/paru/clone "
        f"/home/{username}/.cache/pip "
        f"/home/{username}/.local/state"
    )
    azahar_requested = any(p in AZAHAR_PACKAGES for p in extra_packages)
    proton_drive_requested = PROTON_DRIVE_PACKAGE in extra_packages
    if azahar_requested or proton_drive_requested:
        _install_azahar_build_toolchain()
    recipe_packages = _recipe_packages(extra_packages)
    other_packages = [
        p for p in extra_packages
        if p not in AZAHAR_PACKAGES and p != PROTON_DRIVE_PACKAGE
        and p not in recipe_packages
    ]
    if other_packages:
        _paru_install(other_packages, username)
    for name in recipe_packages:
        recipe = RECIPES / name
        install_local_package(name, username, recipe, fingerprint({"recipe": recipe}))
    install_retroarch_cores(retroarch_cores or [], username)
    if azahar_requested:
        install_azahar(username, _paru_install)
    if proton_drive_requested:
        install_proton_drive(username)
    _install_supported_protonvpn_stack()
    _install_qca_openssl_compatibility_package(username)
    _install_patched_packages(username)


def _recipe_packages(packages: list[str]) -> list[str]:
    """Return the packages built from their own recipe, ``package/<name>/PKGBUILD``.

    Such a package (an AUR recipe kept here after review, or one of our own)
    is never taken from the AUR: only a change made in this repository
    reaches the machines. Proton Drive has its own step, which also builds
    its code.
    """
    return [
        p for p in packages
        if p != PROTON_DRIVE_PACKAGE and (RECIPES / p / "PKGBUILD").is_file()
    ]


def _install_makepkg_download_retry() -> None:
    """Make every makepkg build (AUR, patched packages) retry failed downloads."""
    copy_project_file(
        "config/makepkg/x86-64-setup-download-retry.conf",
        build_path("/etc/makepkg.conf.d/x86-64-setup-download-retry.conf"),
    )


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
            check=False,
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

    raise CommandError(f"paru -S {packages_str}", last_returncode or 1)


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
    result = chroot(command, check=False)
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
    result = chroot(command, check=False)
    return result.returncode == 0


def _install_patched_packages(username: str) -> None:
    """Install every locally patched package and its upgrade hook."""
    for package in _PATCHED_PACKAGES:
        _install_patched_package(package, username)


def _install_patched_package(package: PatchedPackage, username: str) -> None:
    """Install one package's patch assets, helper and hook, then build it.

    The source patch and its upgrade hook are kept in setup rather than
    maintaining a permanently forked distribution package.
    """
    name = package.name
    source = _PATCHED_PACKAGE_ROOT / name
    helper_name = f"x86-64-setup-patch-{name}"
    hook_name = f"90-x86-64-setup-{name}.hook"
    helper_target = f"/usr/local/sbin/{helper_name}"

    _install_patched_package_cache()
    if not source.is_dir():
        raise RuntimeError(f"Missing local {name} package source: {source}")
    missing_files = [
        file_name
        for file_name in ("PKGBUILD.in", helper_name, package.patch, hook_name)
        if not (source / file_name).is_file()
    ]
    if missing_files:
        raise RuntimeError(
            f"Missing {name} patch assets: " + ", ".join(missing_files)
        )

    asset_target = build_path(f"/usr/share/x86-64-setup/{name}")
    asset_target.mkdir(parents=True, exist_ok=True)
    for file_name in ("PKGBUILD.in", package.patch):
        shutil.copy2(source / file_name, asset_target / file_name)

    helper_path = build_path(helper_target)
    helper_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source / helper_name, helper_path)
    helper_path.chmod(0o755)

    hook_path = build_path(f"/etc/pacman.d/hooks/{hook_name}")
    hook_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source / hook_name, hook_path)

    write_file(
        build_path(f"/etc/x86-64-setup/{name}.conf"),
        f"BUILD_USER={username}\n",
    )
    chroot(
        "pacman -S --needed --noconfirm " + " ".join(package.build_dependencies)
    )
    chroot(f"{helper_target} --initial")


def _install_patched_package_cache() -> None:
    """Share cache helpers; archives live under the persistent pacman cache."""
    source = PROJECT_ROOT / "package/patched-cache.sh"
    write_file(build_path("/usr/share/x86-64-setup/patched-cache.sh"), source.read_text())
