import hashlib
import json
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
_LOCAL_PACKAGE_CACHE = "/var/cache/arch-setup/local-packages"
_LOCAL_PACKAGE_SOURCE_CACHE = f"{_LOCAL_PACKAGE_CACHE}/sources"
_LOCAL_PACKAGE_ARTIFACT_CACHE = f"{_LOCAL_PACKAGE_CACHE}/packages"
_LOCAL_PACKAGE_CACHE_METADATA = ".arch-setup-cache.json"
_LOCAL_PACKAGE_ALWAYS_REFRESH = {
    "libretro-azahar-git",
    "rpcs3-bin",
    "shadps4-qtlauncher-pre-release-bin",
}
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

    _prepare_local_package_cache(username)
    for package in packages:
        source_name = _LOCAL_PACKAGE_SOURCES[package]
        _build_or_install_local_package(
            _LOCAL_PACKAGE_SOURCE_ROOT / source_name,
            package,
            username,
            cache_name=source_name,
            work_target=f"{_LOCAL_PACKAGE_TARGET}/{source_name}",
        )


def _prepare_local_package_cache(username: str) -> None:
    """Create the persistent source and package cache directories."""
    for path in (
        build_path(_LOCAL_PACKAGE_CACHE),
        build_path(_LOCAL_PACKAGE_SOURCE_CACHE),
        build_path(_LOCAL_PACKAGE_ARTIFACT_CACHE),
    ):
        path.mkdir(parents=True, exist_ok=True)

    chroot(
        f"chown {username}:{username} {_LOCAL_PACKAGE_CACHE} "
        f"{_LOCAL_PACKAGE_SOURCE_CACHE} {_LOCAL_PACKAGE_ARTIFACT_CACHE}"
    )


def _recipe_digest(source_path: Path) -> str:
    """Return a deterministic digest for all files in a checked-in recipe."""
    digest = hashlib.sha256()
    for path in sorted(
        candidate for candidate in source_path.rglob("*") if candidate.is_file()
    ):
        relative_path = path.relative_to(source_path).as_posix().encode()
        content = path.read_bytes()
        digest.update(len(relative_path).to_bytes(8, "big"))
        digest.update(relative_path)
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return digest.hexdigest()


def _package_artifacts(artifact_dir: Path, package: str) -> list[Path]:
    """Find package archives for one package in a persistent artifact cache."""
    prefix = f"{package}-"
    return sorted(
        path
        for path in artifact_dir.glob("*.pkg.tar.*")
        if path.is_file()
        and not path.name.endswith(".sig")
        and path.name.startswith(prefix)
    )


def _cached_package_artifacts(
    artifact_dir: Path,
    package: str,
    recipe_hash: str,
) -> list[Path]:
    """Return a valid cached build, or an empty list when it is stale."""
    if package in _LOCAL_PACKAGE_ALWAYS_REFRESH:
        return []

    metadata_path = artifact_dir / _LOCAL_PACKAGE_CACHE_METADATA
    try:
        metadata = json.loads(metadata_path.read_text())
    except (OSError, json.JSONDecodeError):
        return []

    if metadata.get("recipe_hash") != recipe_hash:
        return []

    artifact_names = metadata.get("artifacts")
    if not isinstance(artifact_names, list) or not artifact_names:
        return []

    artifacts = []
    for artifact_name in artifact_names:
        if not isinstance(artifact_name, str) or Path(artifact_name).name != artifact_name:
            return []
        artifact = artifact_dir / artifact_name
        if not artifact.is_file():
            return []
        artifacts.append(artifact)

    selected = [
        artifact
        for artifact in artifacts
        if not artifact.name.endswith(".sig")
        and artifact.name.startswith(f"{package}-")
    ]
    return selected


def _clear_package_artifact_cache(artifact_dir: Path) -> None:
    """Remove only stale archives and metadata for one recipe."""
    artifact_dir.mkdir(parents=True, exist_ok=True)
    for artifact in artifact_dir.glob("*.pkg.tar.*"):
        if artifact.is_file():
            artifact.unlink()
    (artifact_dir / _LOCAL_PACKAGE_CACHE_METADATA).unlink(missing_ok=True)


def _write_package_cache_metadata(artifact_dir: Path, recipe_hash: str) -> None:
    """Record the recipe digest and output names after a successful build."""
    artifact_names = sorted(
        path.name
        for path in artifact_dir.glob("*.pkg.tar.*")
        if path.is_file() and not path.name.endswith(".sig")
    )
    if not artifact_names:
        raise RuntimeError(f"Local package build produced no artifacts in {artifact_dir}")

    metadata = {"artifacts": artifact_names, "recipe_hash": recipe_hash}
    (artifact_dir / _LOCAL_PACKAGE_CACHE_METADATA).write_text(
        json.dumps(metadata, indent=2, sort_keys=True) + "\n"
    )


def _install_cached_package(artifacts: list[Path], cache_name: str) -> None:
    """Install exact archives from a persistent cache."""
    artifact_paths = " ".join(
        f"{_LOCAL_PACKAGE_ARTIFACT_CACHE}/{cache_name}/{artifact.name}"
        for artifact in artifacts
    )
    chroot(f"pacman -U --noconfirm {artifact_paths}")


def _build_or_install_local_package(
    source_path: Path,
    package: str,
    username: str,
    *,
    cache_name: str,
    work_target: str,
) -> None:
    """Reuse a valid cached package or build it into the persistent cache."""
    if not source_path.is_dir():
        raise RuntimeError(f"Missing local package source: {source_path}")

    recipe_hash = _recipe_digest(source_path)
    source_cache_target = f"{_LOCAL_PACKAGE_SOURCE_CACHE}/{cache_name}"
    artifact_cache_target = f"{_LOCAL_PACKAGE_ARTIFACT_CACHE}/{cache_name}"
    source_cache_dir = build_path(source_cache_target)
    artifact_cache_dir = build_path(artifact_cache_target)
    source_cache_dir.mkdir(parents=True, exist_ok=True)
    artifact_cache_dir.mkdir(parents=True, exist_ok=True)

    cached = _cached_package_artifacts(artifact_cache_dir, package, recipe_hash)
    if cached:
        logger.info("Using cached local package build: %s", package)
        _install_cached_package(cached, cache_name)
        return

    logger.info("Building local package: %s", package)
    _clear_package_artifact_cache(artifact_cache_dir)
    chroot(
        f"mkdir -p {source_cache_target} {artifact_cache_target} && "
        f"chown {username}:{username} {source_cache_target} {artifact_cache_target}"
    )

    work_path = build_path(work_target)
    if work_path.exists():
        shutil.rmtree(work_path)
    shutil.copytree(source_path, work_path)

    try:
        chroot(f"chown -R {username}:{username} {work_target}")
        chroot_user(
            f"cd {work_target} && "
            f"SRCDEST={source_cache_target} PKGDEST={artifact_cache_target} "
            "makepkg --cleanbuild --force --syncdeps --noconfirm",
            username,
        )
        artifacts = _package_artifacts(artifact_cache_dir, package)
        if not artifacts:
            raise RuntimeError(
                f"Local package build produced no {package} artifact in "
                f"{artifact_cache_dir}"
            )
        _write_package_cache_metadata(artifact_cache_dir, recipe_hash)
        _install_cached_package(artifacts, cache_name)
    finally:
        shutil.rmtree(work_path, ignore_errors=True)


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

    _prepare_local_package_cache(username)
    _build_or_install_local_package(
        _QCA_PACKAGE_SOURCE,
        "qca-qt6",
        username,
        cache_name="qca-qt6",
        work_target=_QCA_PACKAGE_TARGET,
    )


def _qca_compatibility_package_is_needed() -> bool:
    """Return whether qca-qt6 predates the locally patched package."""
    command = (
        "sh -c 'version=$(pacman -Q qca-qt6 2>/dev/null | cut -d\" \" -f2); "
        f"test -z \"$version\" || test \"$(vercmp \"$version\" "
        f'"{_QCA_COMPATIBILITY_VERSION}")\" -lt 0\''
    )
    result = chroot(command, exit_on_non_zero_returncode=False)
    return result.returncode == 0
