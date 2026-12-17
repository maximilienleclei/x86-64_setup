import logging
import shutil
from dataclasses import dataclass

from config.hosts import REPOSITORY_KWIN_HOSTS
from util.shell import (
    run_cmd, chroot, chroot_user, copy_project_file, write_file,
    build_path, BUILD_ROOT, PROJECT_ROOT,
)
from build.hc_proton_drive import PROTON_DRIVE_PACKAGE, install_proton_drive
from build.hd_retroarch_cores import install_retroarch_cores
from build.he_upstream_packages import install_upstream_package, upstream_packages
from util.local_package import fingerprint, install_local_package, recipe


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

_QCA_PACKAGE_SOURCE = recipe("qca-qt6")
_QCA_PACKAGE_TARGET = "/var/tmp/x86-64-setup-qca-qt6"
_QCA_COMPATIBILITY_VERSION = "2.3.10-8.1"


@dataclass(frozen=True)
class PatchedPackage:
    """A repository package that is rebuilt locally with one source patch.

    Its recipe folder (``package/<name>/`` next to what it is for) must contain ``PKGBUILD.in``, the patch,
    ``x86-64-setup-patch-<name>`` (rebuilds and installs the package) and
    ``90-x86-64-setup-<name>.hook`` (re-runs the helper after each upgrade).
    """

    name: str
    patch: str
    #: Installed now, because the pacman hook cannot install build
    #: dependencies while pacman itself is running.
    build_dependencies: tuple[str, ...]
    #: Hosts that keep the repository's package as it is: no patch, no hook.
    skipped_on: frozenset[str] = frozenset()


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
    # KRDP's tray icon (the remote screens' server, build/nb_setup_app_services.py)
    # only says the server runs and offers Quit; it does nothing when clicked,
    # and Plasma can only move it into the tray's overflow, not hide it. The
    # patch leaves it out; System Settings' Remote Desktop page stops the server.
    # It also streams the main screen alone (krdp_server.sh's --monitor): the
    # one KWin puts first, looked up at each connection, as screens are turned
    # on and off (desktop's display-* commands) and change order when they wake.
    PatchedPackage(
        "krdp",
        "krdp.patch",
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
    # Plasma's popups show a resize cursor on every edge away from the panel,
    # even when the popup has one fixed size (the start menu,
    # org.prosume.plasma.kickoffflat's FullRepresentation.qml). The patch
    # leaves out the resize edges in a direction where the popup's smallest
    # and largest sizes are the same. The new build is used from the next login.
    PatchedPackage(
        "libplasma",
        "libplasma-fixed-size-popup.patch",
        ("extra-cmake-modules", "kdoctools", "plasma-wayland-protocols", "wayland-protocols"),
    ),
    # KWin crashes at startup when a drawing tablet's pen sends events while
    # the input backend is being added, before the workspace exists
    # (Workspace::activeOutput() on a null workspace). The crash loop ends the
    # session and SDDM falls back to its login screen. The patch skips the
    # pen position until the workspace exists; the tablet handlers ignore
    # those early events anyway. The patch also has the blur effect blur what
    # is behind the windows, panel and popups that the translucent windows
    # script (config/system/Plasma/translucent_windows/) makes almost solid;
    # by itself it only does so for those that ask for it. What is blurred is kept,
    # and only what changes behind the window is blurred again: KWin blurs it all
    # again in each frame that touches the window, which legion's integrated GPU
    # can't at 4K (the start menu opened at 37 fps over three windows). The new
    # build is used from the next login.
    # Not on the macbook: the tablet is never plugged into it, and building
    # KWin there takes hours at each new KWin release. Nothing is blurred there, so
    # that script leaves those windows solid.
    PatchedPackage(
        "kwin",
        "kwin.patch",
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
        skipped_on=REPOSITORY_KWIN_HOSTS,
    ),
)


def h_install_packages(
    extra_packages: list[str], username: str, retroarch_cores: list[str] | None = None,
    hostname: str = "",
) -> None:
    """Install the extra packages, then RetroArch's cores.

    Nothing comes from the AUR: a package is taken from the repositories,
    built from its recipe (a ``package/<name>/`` folder) or built from its project's newest
    release (``build/he_upstream_packages.py``).
    """
    _install_makepkg_download_retry()
    _mount_cache_dirs(username)
    chroot(f"mkdir -p /home/{username}/.local/state")
    chroot(
        f"chown -R {username}:{username} "
        f"/home/{username}/.cache/paru/clone "
        f"/home/{username}/.cache/pip "
        f"/home/{username}/.local/state"
    )
    proton_drive_requested = PROTON_DRIVE_PACKAGE in extra_packages
    if proton_drive_requested:
        _install_rust_build_toolchain()
    recipe_packages = _recipe_packages(extra_packages)
    released_packages = upstream_packages(extra_packages)
    other_packages = [
        p for p in extra_packages
        if p != PROTON_DRIVE_PACKAGE
        and p not in recipe_packages and p not in released_packages
    ]
    if other_packages:
        _repository_install(other_packages)
    for name in recipe_packages:
        folder = recipe(name)
        install_local_package(name, username, folder, fingerprint({"recipe": folder}))
    for name in released_packages:
        install_upstream_package(name, username)
    install_retroarch_cores(retroarch_cores or [], username)
    if proton_drive_requested:
        install_proton_drive(username)
    _install_supported_protonvpn_stack()
    _install_qca_openssl_compatibility_package(username)
    _install_patched_packages(username, hostname)


def _recipe_packages(packages: list[str]) -> list[str]:
    """Return the packages built from their own recipe, a ``package/<name>/PKGBUILD``.

    Such a package (a recipe kept here after review, or one of our own):
    only a change made in this repository reaches the machines. Proton Drive
    has its own step, which also builds its code.
    """
    return [
        p for p in packages
        if p != PROTON_DRIVE_PACKAGE and (recipe(p) / "PKGBUILD").is_file()
    ]


def _install_makepkg_download_retry() -> None:
    """Make every makepkg build (recipes, patched packages) retry failed downloads."""
    copy_project_file(
        "config/system/makepkg/x86-64-setup-download-retry.conf",
        build_path("/etc/makepkg.conf.d/x86-64-setup-download-retry.conf"),
    )


def _install_rust_build_toolchain() -> None:
    """Keep Arch's Rust compiler paired with its matching LLVM runtime.

    Optimized CachyOS repositories take precedence globally, but Arch's Rust
    package can fail at startup when it loads a same-version CachyOS LLVM build
    with different symbol versioning. Force the matching repository pair before
    Proton Drive's Rust code compiles, then fail early if it is broken.
    """
    chroot("pacman -S --noconfirm extra/llvm-libs extra/rust")
    chroot("rustc --version")


def _mount_cache_dirs(username: str) -> None:
    """Bind mount the package build and pip cache directories for persistence across rebuilds.

    The build cache keeps its old name, ``~/.cache/paru/clone``.
    """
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


def _repository_install(packages: list[str]) -> None:
    """Install ``packages`` from the repositories (never the AUR)."""
    # --ask 4 auto-accepts removing conflicting packages (e.g. iptables -> iptables-nft)
    chroot("pacman -S --needed --noconfirm --ask 4 " + " ".join(packages))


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


def _install_patched_packages(username: str, hostname: str) -> None:
    """Install every locally patched package this host uses, and its upgrade hook."""
    for package in _PATCHED_PACKAGES:
        if hostname not in package.skipped_on:
            _install_patched_package(package, username)


def _install_patched_package(package: PatchedPackage, username: str) -> None:
    """Install one package's patch assets, helper and hook, then build it.

    The source patch and its upgrade hook are kept in setup rather than
    maintaining a permanently forked distribution package.
    """
    name = package.name
    source = recipe(name)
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
    source = PROJECT_ROOT / "config/setup/patched_packages/patched-cache.sh"
    write_file(build_path("/usr/share/x86-64-setup/patched-cache.sh"), source.read_text())
