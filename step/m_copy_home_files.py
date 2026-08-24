from pathlib import Path
from util.shell import run_cmd, chroot, user_home, HostName
from util.dot_desktop import remove_uninstalled_desktop_files

PROJECT_ROOT = Path(__file__).parent.parent
_OBSOLETE_HOME_DESKTOP_FILES = ("ProtonVPN.desktop",)


def m_copy_home_files(username: str, hostname: HostName) -> None:
    """Copy pre-configured home files to user's home directory."""
    home_file_dir = PROJECT_ROOT / "home_file"
    home = user_home(username)

    # Copy home files for all machines
    run_cmd(f"cp -r {home_file_dir}/all/. {home}/")

    # Copy hostname-specific home files (overwrites if exists)
    host_home_file = home_file_dir / hostname
    if host_home_file.exists():
        run_cmd(f"cp -r {host_home_file}/. {home}/")

    _remove_obsolete_home_desktop_files(home / ".local/share/applications")

    # Remove desktop files for packages not installed on this host
    apps_dir = home / ".local/share/applications"
    remove_uninstalled_desktop_files(apps_dir, chroot)

    # Fix ownership
    chroot(f"chown -R {username}:{username} /home/{username}")


def _remove_obsolete_home_desktop_files(apps_dir: Path) -> None:
    """Remove launchers superseded by the current desktop-entry overrides."""
    for name in _OBSOLETE_HOME_DESKTOP_FILES:
        path = apps_dir / name
        if path.exists():
            path.unlink()
