from utils.shell import run_cmd


def f_setup_persistence(persisting_dirs: list[str], username: str, root: str = "/mnt"):
    # Create persist directories
    setup_persistence(persisting_dirs, username, root)
    # Generate and install mount script and systemd service
    generate_persist_mount_script(persisting_dirs, username, root)
    install_persist_mount_service(root)


def setup_persistence(persisting_dirs: list[str], username: str, root: str = "/mnt"):
    # Create persist directories that will survive reboots
    for dir_path in persisting_dirs:
        # Expand ~ and relative paths to user home
        if dir_path.startswith("~"):
            dir_path = f"/home/{username}{dir_path[1:]}"
        elif not dir_path.startswith("/"):
            dir_path = f"/home/{username}/{dir_path}"
        run_cmd(f"mkdir -p {root}/persist{dir_path}")


def generate_persist_mount_script(persisting_dirs: list[str], username: str, root: str = "/mnt"):
    # Generate mount script from config
    run_cmd(f"mkdir -p {root}/usr/local/bin")

    # Build mount commands from persisting_dirs config
    mount_commands = []
    for dir_path in persisting_dirs:
        # Expand ~ and relative paths to user home
        if dir_path.startswith("~"):
            expanded_path = f"/home/{username}{dir_path[1:]}"
        elif not dir_path.startswith("/"):
            expanded_path = f"/home/{username}/{dir_path}"
        else:
            expanded_path = dir_path

        # Create mount command for this directory
        persist_path = f"/persist{expanded_path}"
        mount_cmd = f'[ -d "{persist_path}" ] && mkdir -p "{expanded_path}" && mount --bind "{persist_path}" "{expanded_path}"'
        # Only change ownership for home directories
        if expanded_path.startswith("/home/"):
            mount_cmd += f' && chown {username}:{username} "{expanded_path}"'
        mount_commands.append(mount_cmd)

    # Build the full script
    script = """#!/bin/bash
# Mount persisting directories to live system on boot
# Auto-generated from persisting_dirs config during system setup

set -e

"""
    script += "\n".join(mount_commands)
    script += "\n\necho 'Persisting directories mounted'\n"

    # Write script to file
    script_path = f"{root}/usr/local/bin/mount-persisting-dirs.sh"
    with open(script_path, "w") as f:
        f.write(script)
    # Make executable
    run_cmd(f"chmod +x {script_path}")


def install_persist_mount_service(root: str = "/mnt"):
    # Create systemd service that runs mount script early on boot
    run_cmd(f"mkdir -p {root}/etc/systemd/system")

    # Service unit that bind mounts persisting directories
    service_content = """[Unit]
Description=Mount persisting directories
# Don't auto-add default shutdown dependencies (we don't need them)
DefaultDependencies=no
# Run after filesystem prep is done (LUKS unlocked, drives recognized)
After=local-fs-pre.target
# Run before main filesystem mounting target (so bind mounts happen early)
Before=local-fs.target

[Service]
# Run script once and exit (not a daemon that stays running)
Type=oneshot
# The script to run
ExecStart=/usr/local/bin/mount-persisting-dirs.sh
# Keep service marked as active even after it finishes
RemainAfterExit=yes

[Install]
# Enable this service when something wants the filesystem target
WantedBy=local-fs.target
"""

    # Write service file
    service_path = f"{root}/etc/systemd/system/mount-persisting-dirs.service"
    with open(service_path, "w") as f:
        f.write(service_content)

    # Enable the service
    run_cmd(f"arch-chroot {root} systemctl enable mount-persisting-dirs.service")
