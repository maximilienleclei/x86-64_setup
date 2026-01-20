from pathlib import Path
from utils.shell import run_cmd, chroot, user_home, HostName

PROJECT_ROOT = Path(__file__).parent.parent


def m_copy_home_files(username: str, hostname: HostName) -> None:
    """Copy pre-configured home files to user's home directory."""
    clean_home_files_dir = PROJECT_ROOT / "clean_home_files"
    home = user_home(username)

    # Copy clean home files for all machines
    run_cmd(f"cp -r {clean_home_files_dir}/all/. {home}/")

    # Copy hostname-specific clean home files (overwrites if exists)
    host_clean_home_files = clean_home_files_dir / hostname
    if host_clean_home_files.exists():
        run_cmd(f"cp -r {host_clean_home_files}/. {home}/")

    # Fix ownership
    chroot(f"chown -R {username}:{username} /home/{username}")
