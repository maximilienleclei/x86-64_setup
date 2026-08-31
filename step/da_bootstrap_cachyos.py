import logging
import tempfile
from pathlib import Path

from util.keyserver import KEYSERVER_CANDIDATES, configure_gpg_keyserver
from util.shell import run_cmd

logger = logging.getLogger(__name__)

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


def _bootstrap_cachyos_packages(
    *,
    run_cmd_fn=run_cmd,
    configure_gpg_keyserver_fn=configure_gpg_keyserver,
) -> None:
    """Download and verify CachyOS repository bootstrap packages online."""
    logger.info("Bootstrapping CachyOS repository metadata from the official mirror")
    run_cmd_fn("pacman-key --init")
    key_result = None
    pacman_gpg_dir = Path("/etc/pacman.d/gnupg")
    for attempt, keyserver in enumerate(KEYSERVER_CANDIDATES, start=1):
        configure_gpg_keyserver_fn(pacman_gpg_dir, keyserver)
        run_cmd_fn(
            "gpgconf --homedir /etc/pacman.d/gnupg --kill dirmngr "
            ">/dev/null 2>&1 || true"
        )
        key_result = run_cmd_fn(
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
    run_cmd_fn(f"pacman-key --lsign-key {_CACHYOS_REPOSITORY_KEY}")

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
        run_cmd_fn(
            f"pacman --config {config_path} -Sy --noconfirm --needed "
            f"--overwrite '/usr/share/pacman/keyrings/*' {packages}"
        )
        run_cmd_fn("pacman-key --populate archlinux cachyos")
    finally:
        if config_path is not None:
            config_path.unlink(missing_ok=True)
