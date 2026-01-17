from utils.shell import run_cmd


def c_mount_persistence_dirs(persisting_dirs: list[str], username: str):
    """
    Phase 1 of persistence setup: Create directories and bind mount them.
    This runs BEFORE d_setup_os_core so pacman cache is available during pacstrap.
    """
    mkdir_bind_persistence_dirs(persisting_dirs, username)
    generate_persist_mount_script(persisting_dirs, username)


def mkdir_bind_persistence_dirs(persisting_dirs: list[str], username: str):
    for dir_path in persisting_dirs:
        if dir_path.startswith("~"):
            dir_path = f"/home/{username}{dir_path[1:]}"
        elif not dir_path.startswith("/"):
            dir_path = f"/home/{username}/{dir_path}"
        run_cmd(f"mkdir -p /mnt/build/persist{dir_path}")
        run_cmd(f"mkdir -p /mnt/build/{dir_path}")
        run_cmd(f"mount --bind /mnt/build/persist/{dir_path} /mnt/build/{dir_path}")


def generate_persist_mount_script(persisting_dirs: list[str], username: str):
    mount_commands = []
    for dir_path in persisting_dirs:
        if dir_path.startswith("~"):
            expanded_path = f"/home/{username}{dir_path[1:]}"
        elif not dir_path.startswith("/"):
            expanded_path = f"/home/{username}/{dir_path}"
        else:
            expanded_path = dir_path

        persist_path = f"/persist{expanded_path}"
        mount_cmd = f'[ -d "{persist_path}" ] && mkdir -p "{expanded_path}" && mount --bind "{persist_path}" "{expanded_path}"'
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

    path = "/mnt/build/usr/local/bin/mount-persisting-dirs.sh"
    run_cmd("mkdir -p /mnt/build/usr/local/bin")
    with open(path, "w") as f:
        f.write(script_content)
    run_cmd(f"chmod +x '{path}'")
