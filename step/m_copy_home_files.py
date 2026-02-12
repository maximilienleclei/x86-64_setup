from pathlib import Path
from util.shell import run_cmd, chroot, user_home, HostName

PROJECT_ROOT = Path(__file__).parent.parent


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

    # Fix ownership
    chroot(f"chown -R {username}:{username} /home/{username}")
