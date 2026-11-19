import logging
import tempfile
from pathlib import Path

from util.keyserver import KEYSERVER_CANDIDATES, configure_gpg_keyserver
from util.shell import CommandError, run_cmd

logger = logging.getLogger(__name__)

_CACHYOS_REPOSITORY_KEY = "F3B607488DB35A47"
_CACHYOS_BOOTSTRAP_PACKAGES = (
    "cachyos-keyring",
    "cachyos-mirrorlist",
    "cachyos-v3-mirrorlist",
    "cachyos-v4-mirrorlist",
)
# CachyOS's pacman build, needed by pacstrap for the optimized repositories.
# The Arch live ISO does not have it; an installed system already does.
_CACHYOS_PACMAN_PACKAGE = "pacman"
_CACHYOS_BOOTSTRAP_CONFIG = """[options]
Architecture = auto
SigLevel = Required DatabaseOptional
DisableDownloadTimeout
GPGDir = /etc/pacman.d/gnupg

[cachyos]
Server = https://mirror.cachyos.org/repo/$arch/$repo
"""


def bootstrap_cachyos_packages() -> None:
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
            check=False,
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
        raise CommandError(
            f"pacman-key --recv-keys {_CACHYOS_REPOSITORY_KEY}",
            (key_returncode if key_result else 1) or 1,
        )
    run_cmd(f"pacman-key --lsign-key {_CACHYOS_REPOSITORY_KEY}")

    config_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            prefix="x86-64-setup-cachyos-",
            suffix=".conf",
            delete=False,
        ) as config_file:
            config_file.write(_CACHYOS_BOOTSTRAP_CONFIG)
            config_path = Path(config_file.name)

        packages = " ".join(_bootstrap_packages())
        run_cmd(
            f"pacman --config {config_path} -Sy --noconfirm --needed "
            f"--overwrite '/usr/share/pacman/keyrings/*' {packages}"
        )
        run_cmd("pacman-key --populate archlinux cachyos")
    finally:
        if config_path is not None:
            config_path.unlink(missing_ok=True)


def _bootstrap_packages() -> tuple[str, ...]:
    """Return the packages to install into the environment running the build.

    During ``build.py update`` that environment is the running system. Its
    pacman must not be upgraded on its own: a newer pacman can require
    libraries (for example a new OpenSSL) that the running system does not
    have, and the bootstrap repository cannot provide them. That made every
    update fail until the next reboot into a newer image, which itself
    needs an update. The running system's pacman is already the CachyOS
    build, so only the Arch live ISO needs the package.
    """
    if _live_pacman_is_cachyos_build():
        logger.info("Keeping the running system's CachyOS pacman as it is")
        return _CACHYOS_BOOTSTRAP_PACKAGES
    return (*_CACHYOS_BOOTSTRAP_PACKAGES, _CACHYOS_PACMAN_PACKAGE)


def _live_pacman_is_cachyos_build() -> bool:
    """Return whether the pacman running this build was packaged by CachyOS."""
    result = run_cmd(
        "LC_ALL=C pacman -Qi pacman 2>/dev/null | "
        "grep -q '^Packager.*CachyOS'",
        check=False,
    )
    return result.returncode == 0
