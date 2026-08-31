import logging
import shutil
from pathlib import Path

from util.shell import run_cmd, chroot, chroot_user, write_file, build_path, BUILD_ROOT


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

_LOCAL_PACKAGE_SOURCE_ROOT = Path(__file__).resolve().parent.parent / "package"
_LOCAL_PACKAGE_TARGET = "/var/tmp/arch-setup-local-packages"
_LEGACY_PACKAGE_NAMES = (
    "paru",
    "sunshine-bin",
    "vscodium-bin",
    "maliit-keyboard",
)
_LOCAL_PACKAGE_SOURCES = {
    "dropbox": "dropbox",
    "libretro-gearsystem": "libretro-gearsystem",
    "ludusavi-bin": "ludusavi-bin",
    "proton-ge-custom-bin": "proton-ge-custom-bin",
    "proton-pass-bin": "proton-pass-bin",
    "wechat-bin": "wechat-bin",
    "cemu": "cemu",
    "libretro-azahar-git": "azahar-git",
    "rpcs3-bin": "rpcs3-bin",
    "shadps4-qtlauncher-pre-release-bin": "shadps4-qtlauncher-pre-release-bin",
    "forticlient-vpn": "forticlient-vpn",
    "applesmc-next-dkms": "applesmc-next-dkms",
    "mediatek-mt7927-dkms": "mediatek-mt7927-dkms",
}
_QCA_PACKAGE_SOURCE = Path(__file__).resolve().parent.parent / "package/qca-qt6"
_QCA_PACKAGE_TARGET = "/var/tmp/arch-setup-qca-qt6"
_QCA_COMPATIBILITY_VERSION = "2.3.10-8.1"


def h_install_packages(extra_packages: list[str], username: str) -> None:
    """Install repository packages and build project-owned packages locally."""
    _mount_pip_cache(username)
    chroot(f"chown -R {username}:{username} /home/{username}")
    _remove_legacy_package_names()
    repository_packages, local_packages = _split_extra_packages(extra_packages)
    if repository_packages:
        chroot(
            "pacman -S --noconfirm --needed "
            + " ".join(repository_packages)
        )
    _install_local_packages(local_packages, username)
    _install_supported_protonvpn_stack()
    _install_qca_openssl_compatibility_package(username)


def _mount_pip_cache(username: str) -> None:
    """Bind mount the pip cache used by local package builds."""
    persist_pip = BUILD_ROOT / "persist/home" / username / ".cache/pip"
    build_pip = BUILD_ROOT / "home" / username / ".cache/pip"

    for path in [persist_pip, build_pip]:
        path.mkdir(parents=True, exist_ok=True)

    run_cmd(f"mount --bind {persist_pip} {build_pip}")


def _split_extra_packages(packages: list[str]) -> tuple[list[str], list[str]]:
    """Separate repository packages from recipes maintained in this project."""
    repository_packages = []
    local_packages = []
    for package in packages:
        if package in _LOCAL_PACKAGE_SOURCES:
            local_packages.append(package)
        else:
            repository_packages.append(package)
    return repository_packages, local_packages


def _remove_legacy_package_names() -> None:
    """Remove package names from the former helper/replacement setup."""
    for package in _LEGACY_PACKAGE_NAMES:
        chroot(
            f"pacman -Q {package} >/dev/null 2>&1 && "
            f"pacman -R --noconfirm {package} || true"
        )


def _install_local_packages(packages: list[str], username: str) -> None:
    """Build and install project-owned package recipes inside the target."""
    if not packages:
        return

    package_target = build_path(_LOCAL_PACKAGE_TARGET)
    if package_target.exists():
        shutil.rmtree(package_target)
    package_target.mkdir(parents=True)

    try:
        for package in packages:
            source_name = _LOCAL_PACKAGE_SOURCES[package]
            source_path = _LOCAL_PACKAGE_SOURCE_ROOT / source_name
            if not source_path.is_dir():
                raise RuntimeError(f"Missing local package source: {source_path}")

            target_path = package_target / source_name
            shutil.copytree(source_path, target_path)
            target = f"{_LOCAL_PACKAGE_TARGET}/{source_name}"
            chroot(f"chown -R {username}:{username} {target}")
            chroot_user(
                f"cd {target} && makepkg --cleanbuild --syncdeps --noconfirm",
                username,
            )
            artifact_glob = f"{target}/{package}-*.pkg.tar.*"
            chroot(
                "sh -c 'pacman -U --noconfirm "
                f"{artifact_glob}'"
            )
    finally:
        shutil.rmtree(package_target, ignore_errors=True)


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
