from utils.shell import run_cmd, write_file, build_path, BUILD_ROOT


def c_mount_persistence_dirs(persisting_dirs: list[str], username: str) -> None:
    """
    Phase 1 of persistence setup: Create directories and bind mount them.
    This runs BEFORE d_setup_os_core so pacman cache is available during pacstrap.
    """
    _mkdir_bind_persistence_dirs(persisting_dirs, username)
    _generate_persist_mount_script(persisting_dirs, username)


def _expand_path(dir_path: str, username: str) -> str:
    """Expand ~ and relative paths to absolute paths."""
    if dir_path.startswith("~"):
        return f"/home/{username}{dir_path[1:]}"
    elif not dir_path.startswith("/"):
        return f"/home/{username}/{dir_path}"
    return dir_path


def _mkdir_bind_persistence_dirs(persisting_dirs: list[str], username: str) -> None:
    """Create directories and bind mount them from persist to build."""
    for dir_path in persisting_dirs:
        expanded = _expand_path(dir_path, username)
        persist_path = BUILD_ROOT / f"persist{expanded}"
        build_path_dir = BUILD_ROOT / expanded.lstrip("/")

        persist_path.mkdir(parents=True, exist_ok=True)
        build_path_dir.mkdir(parents=True, exist_ok=True)
        run_cmd(f"mount --bind {persist_path} {build_path_dir}")


def _generate_persist_mount_script(persisting_dirs: list[str], username: str) -> None:
    """Generate the runtime script that mounts persisting directories after boot."""
    mount_commands = []
    for dir_path in persisting_dirs:
        expanded = _expand_path(dir_path, username)
        persist_path = f"/persist{expanded}"
        mount_cmd = f'mkdir -p "{persist_path}" "{expanded}" && mount --bind "{persist_path}" "{expanded}"'
        mount_commands.append(mount_cmd)

    script_content = f"""#!/bin/bash
set -e

# Ensure persist partition is available
if ! mountpoint -q /persist; then
    echo "Error: /persist is not mounted. Aborting bind mounts."
    exit 1
fi

{chr(10).join(mount_commands)}

# Simplify ownership: Fix the entire home directory in one go
chown -R {username}:{username} /home/{username}

echo 'Persisting directories mounted and ownership verified.'
"""

    script_path = build_path("/usr/local/bin/mount-persisting-dirs.sh")
    write_file(script_path, script_content, mode=0o755)
