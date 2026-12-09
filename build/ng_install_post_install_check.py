"""x86-64-setup-check: what is still missing or broken on this machine.

The command (config/setup/post_install_check/post_install_check.py) is the same on
every host; what this host should have is written next to it at build time,
from the configuration: /etc/x86-64-setup/post-install-check.
"""

import json
from pathlib import Path

import util.disk_password as disk_password
from config.hosts import HOSTS
from build.nb_setup_app_services import (
    CLIPBOARD_PUSH_KEY,
    CLIPBOARD_SYNC_CA,
    CLIPBOARD_SYNC_DEVICES,
    CLIPBOARD_SYNC_TLS,
    JELLYFIN_PATH,
    KRDP_PASSWORD,
    PORKBUN_KEY,
)
from build.oea_configure_plasma_basics import LOCATION
from util.login_password import MAIN_CHECKOUT, SYNCED_HASH_PATH
from util.shell import PROJECT_ROOT, HostName, build_path, copy_project_file, write_file

SETTINGS = "/etc/x86-64-setup/post-install-check"


def needed_secrets(hostname: HostName, hub: bool) -> list[str]:
    """The private/secrets/ files this host's build reads (checkout-relative paths)."""
    paths = [
        SYNCED_HASH_PATH,
        disk_password.encrypted_password_path(hostname),
        disk_password.public_key_path(hostname),
        KRDP_PASSWORD,
        LOCATION,
        CLIPBOARD_PUSH_KEY,
        CLIPBOARD_SYNC_TLS.with_suffix(".crt"),
    ]
    if hub:
        paths += [
            CLIPBOARD_SYNC_CA.with_suffix(".crt"),
            CLIPBOARD_SYNC_TLS.with_suffix(".key"),
            JELLYFIN_PATH,
            PORKBUN_KEY,
        ]
    else:
        paths += [CLIPBOARD_SYNC_DEVICES / f"{hostname}.crt", CLIPBOARD_SYNC_DEVICES / f"{hostname}.key"]
    return [str(_relative(path)) for path in paths]


def _relative(path: Path) -> Path:
    # Not resolved: a worktree's private/secrets/ is a link to the main checkout's (build.py)
    return path.relative_to(PROJECT_ROOT)


def install_post_install_check(
    hostname: HostName, hub: bool, llm_direct_link: dict[str, str] | None
) -> None:
    """Install x86-64-setup-check and what it should find on this host.

    `hub`: this host runs Headscale, Jellyfin, Syncthing and the hubs of
    Clipboard Sync and Pi Remote (build/n_setup_apps.py says which one).
    """
    copy_project_file(
        "config/setup/post_install_check/post_install_check.py",
        build_path("/usr/local/bin/x86-64-setup-check"),
        mode=0o755,
    )
    settings = {
        "host": hostname,
        "hosts": list(HOSTS),
        "checkout": str(MAIN_CHECKOUT),
        "hub": hub,
        "secrets": needed_secrets(hostname, hub),
        "llm_direct_link": llm_direct_link,
    }
    write_file(build_path(SETTINGS), json.dumps(settings, indent=1) + "\n")
