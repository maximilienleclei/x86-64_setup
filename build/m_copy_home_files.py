import logging
import os
import shlex
from pathlib import Path
from util.shell import PROJECT_ROOT, build_path, run_cmd, chroot, user_home, HostName
from util.dot_desktop import install_hidden_menu, remove_uninstalled_desktop_files

import build.ma_rename_app_homes as app_homes

logger = logging.getLogger(__name__)

_OBSOLETE_HOME_DESKTOP_FILES = (
    "ProtonVPN.desktop",
    "VideoGameInterface.desktop",
    "qBittorrent.desktop",
)


def m_copy_home_files(username: str, hostname: HostName) -> None:
    """Copy pre-configured home files to user's home directory."""
    home_file_dir = PROJECT_ROOT / "config/home"  # Every machine's
    home = user_home(username)

    # Before anything is written into ~/app (config/home/app/ is).
    app_homes.rename_app_homes(username)

    # Copy home files for all machines
    run_cmd(f"cp -r {shlex.quote(str(home_file_dir))}/. {home}/")

    # Copy hostname-specific home files (overwrites if exists)
    host_home_file = PROJECT_ROOT / "config/host" / hostname / "home"
    if host_home_file.exists():
        run_cmd(f"cp -r {shlex.quote(str(host_home_file))}/. {home}/")

    _create_configured_xdg_directories(home)

    # Generated from HIDDEN_MENU_ENTRIES in config/apps.py.
    install_hidden_menu(home)

    _remove_obsolete_home_desktop_files(home / ".local/share/applications")

    # Remove desktop files for packages not installed on this host: menu entries, and the
    # autostart entries, which would otherwise fail at each login (the Deck's Nextcloud)
    apps_dir = home / ".local/share/applications"
    remove_uninstalled_desktop_files(apps_dir, chroot)
    remove_uninstalled_desktop_files(home / ".config/autostart", chroot)

    # Fix ownership on the non-persistent home tree. Persistent directories
    # are bind-mounted from the live system and may be modified concurrently
    # by running applications, so do not recurse into those mounts.
    chroot(
        f"find /home/{username} -xdev "
        f"-exec chown {username}:{username} {{}} +"
    )
    # -xdev leaves out what home_file put into the persisted directories
    # (~/app is one): on a fresh install it stayed root's, and the installers
    # run as the user next could not write there (~/app/Claude Code/.claude,
    # 2026-12-02). Give the user exactly those entries, not what else the
    # persisted directories hold.
    _own_home_files(username, [home_file_dir, host_home_file])


def _create_configured_xdg_directories(home: Path) -> None:
    """Materialize directories declared by the managed XDG configuration.

    The xdg-user-dirs service may reset missing custom paths instead of
    creating them. Create paths below the build user's home while assembling
    the clean root so the configuration remains valid after boot. These
    directories are intentionally created in the clean root, not added to the
    persistence manifest; their contents remain ephemeral by design.
    """
    config_path = home / ".config/user-dirs.dirs"
    if not config_path.is_file():
        return

    resolved_home = home.resolve()
    for line in config_path.read_text().splitlines():
        entry = line.strip()
        if not entry or entry.startswith("#") or "=" not in entry:
            continue

        key, raw_value = entry.split("=", 1)
        if not key.startswith("XDG_") or not key.endswith("_DIR"):
            continue

        try:
            values = shlex.split(raw_value, comments=False)
        except ValueError:
            logger.warning("Ignoring malformed XDG user directory entry: %s", line)
            continue
        if len(values) != 1:
            continue

        value = values[0]
        if value == "$HOME":
            directory = resolved_home
        elif value.startswith("$HOME/"):
            directory = resolved_home / value.removeprefix("$HOME/")
        elif value.startswith("/"):
            directory = Path(value)
        else:
            continue

        directory = directory.resolve()
        if not directory.is_relative_to(resolved_home):
            logger.warning(
                "Skipping XDG user directory outside home: %s", directory
            )
            continue
        directory.mkdir(parents=True, exist_ok=True)


def _remove_obsolete_home_desktop_files(apps_dir: Path) -> None:
    """Remove launchers superseded by the current desktop-entry overrides."""
    for name in _OBSOLETE_HOME_DESKTOP_FILES:
        path = apps_dir / name
        if path.exists():
            path.unlink()


def _own_home_files(username: str, sources: list[Path]) -> None:
    """Give the user every path the home_file trees ``sources`` put in the home."""
    targets = sorted({
        f"/home/{username}/{path.relative_to(source)}"
        for source in sources
        for path in source.rglob("*")
    })
    # Those still there: the menu entries of apps this machine doesn't have are removed before
    # (the Deck's FortiClient entry, 2026-12-02)
    targets = [target for target in targets if os.path.lexists(build_path(target))]
    if targets:
        chroot(f"chown -h {username}:{username} " + " ".join(shlex.quote(target) for target in targets))


def fix_home_ownership(username: str, mode: str) -> None:
    """What the build made as root in the home becomes the user's, before
    @build is promoted (only files still root's).

    An update leaves the persisted directories alone: they are the running
    system's, bind-mounted, and its apps may be writing in them. A fresh
    install includes them, as root made every file the steps wrote there
    (Brave's preferences, say), except ~/mnt: the storage drives.

    -h: a link is changed, not what it points to. Links into Proton Drive
    point to nothing yet on a fresh install (RetroArch's saves), and chown
    would fail on them (2026-12-02).
    """
    home = f"/home/{username}"
    owner = f"{username}:{username}"
    if mode == "install":
        chroot(
            f"find {home} -path {home}/mnt -prune -o "
            f"-exec chown -h --from=root:root {owner} {{}} +"
        )
    else:
        chroot(f"find {home} -xdev -exec chown -h --from=root:root {owner} {{}} +")
