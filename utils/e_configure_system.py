from pathlib import Path
from utils.shell import run_cmd

PROJECT_ROOT = Path(__file__).parent.parent


def configure_system(username: str, password_hash: str, extra_packages: list[str], hostname: str, persisting_dirs: list[str], sandboxed: dict, root: str = "/mnt"):
    create_user(username, password_hash, root)
    enable_sudo(root)
    install_extra_packages(extra_packages, username, root)
    install_sandboxed_packages(sandboxed, username, root)
    enable_services(root)
    set_hostname(hostname, root)
    setup_persistence(persisting_dirs, username, root)
    generate_persist_mount_script(persisting_dirs, username, root)
    install_persist_mount_service(root)
    copy_dotfiles(username, hostname, root)
    set_locale(root)
    set_timezone(root)


def create_user(username: str, password_hash: str, root: str = "/mnt"):
    # Create user with home directory, add to wheel group for sudo
    run_cmd(f"arch-chroot {root} useradd -m -G wheel -p '{password_hash}' {username}")


def enable_sudo(root: str = "/mnt"):
    # Enable passwordless sudo for wheel group (used when running paru on official packages)
    run_cmd(f"sed -i 's/^# %wheel ALL=(ALL:ALL) NOPASSWD: ALL/%wheel ALL=(ALL:ALL) NOPASSWD: ALL/' {root}/etc/sudoers")


def install_packages_paru(packages: list[str], username: str, root: str = "/mnt", needed: bool = False):
    """Install packages via paru. root=/mnt for install, /mnt/clean for rebuild, empty for live."""
    needed_flag = "--needed " if needed else ""
    # --ask 4 auto-accepts removing conflicting packages (e.g. iptables -> iptables-nft)
    if root:
        run_cmd(f"arch-chroot {root} su - {username} -c 'paru -S --noconfirm --ask 4 {needed_flag}{' '.join(packages)}'")
    else:
        run_cmd(f"paru -S --noconfirm --ask 4 {needed_flag}{' '.join(packages)}")


def install_extra_packages(packages: list[str], username: str, root: str = "/mnt"):
    install_packages_paru(packages, username, root=root)


def setup_sandbox_dir(username: str, sandbox_key: str, root: str = "/mnt"):
    """Create sandbox directory for a sandboxed app."""
    run_cmd(f"mkdir -p {root}/home/{username}/sandboxed/{sandbox_key.lower()}")
    if root:
        run_cmd(f"arch-chroot {root} chown {username}:{username} /home/{username}/sandboxed/{sandbox_key.lower()}")


def install_sandboxed_packages(sandboxed: dict, username: str, root: str = "/mnt", needed: bool = False):
    package_names = [pkg.name for pkg in sandboxed.values()]
    install_packages_paru(package_names, username, root=root, needed=needed)
    for key, pkg in sandboxed.items():
        setup_sandbox_dir(username, key, root=root)
        wrap_dot_desktop_files(pkg.name, sandbox_key=key, username=username, root=root)


def wrap_dot_desktop_files(package_name: str, sandbox_key: str, username: str, root: str = "/mnt"):
    # Find .desktop files installed by the package (paru works for both repo and AUR)
    if root:
        result = run_cmd(f"arch-chroot {root} paru -Ql {package_name} | grep '\\.desktop$'", exit_on_non_zero_returncode=False)
    else:
        result = run_cmd(f"paru -Ql {package_name} | grep '\\.desktop$'", exit_on_non_zero_returncode=False)
    if not result.stdout.strip():
        return
    # Process each .desktop file
    for line in result.stdout.strip().split('\n'):
        dot_desktop_path = line.split()[-1]  # e.g., /usr/share/applications/brave-browser.desktop
        dot_desktop_name = dot_desktop_path.split('/')[-1]
        user_dot_desktop = f"/home/{username}/.local/share/applications/{dot_desktop_name}"
        # Skip if wrapper already exists
        if Path(f"{root}{user_dot_desktop}").exists():
            continue
        # Create user applications directory
        run_cmd(f"mkdir -p {root}/home/{username}/.local/share/applications")
        # Copy .desktop file to user directory
        run_cmd(f"cp {root}{dot_desktop_path} {root}{user_dot_desktop}")
        # Build bwrap command
        bwrap = f"bwrap --dev-bind / / --proc /proc --bind /home/{username}/sandboxed/{sandbox_key.lower()} /home/{username}"
        # Modify Exec= line to use bwrap
        run_cmd(f"sed -i 's|^Exec=|Exec={bwrap} |' {root}{user_dot_desktop}")
        # Fix ownership (skip if live system)
        if root:
            run_cmd(f"arch-chroot {root} chown -R {username}:{username} /home/{username}/.local")


def enable_services(root: str = "/mnt"):
    # Display manager - provides login screen
    run_cmd(f"arch-chroot {root} systemctl enable sddm")
    # Network manager - provides network connectivity
    run_cmd(f"arch-chroot {root} systemctl enable NetworkManager")
    # Bluetooth daemon
    run_cmd(f"arch-chroot {root} systemctl enable bluetooth")


def set_hostname(hostname: str, root: str = "/mnt"):
    run_cmd(f"echo {hostname} > {root}/etc/hostname")


def setup_persistence(persisting_dirs: list[str], username: str, root: str = "/mnt"):
    # Create persist directories that will survive reboots
    for dir_path in persisting_dirs:
        # Expand ~ and relative paths to user home
        if dir_path.startswith("~"):
            dir_path = f"/home/{username}{dir_path[1:]}"
        elif not dir_path.startswith("/"):
            dir_path = f"/home/{username}/{dir_path}"
        run_cmd(f"mkdir -p {root}/persist{dir_path}")


def copy_dotfiles(username: str, hostname: str, root: str = "/mnt"):
    dotfiles_dir = PROJECT_ROOT / "dotfiles"
    user_home = f"{root}/home/{username}"
    # Copy dotfiles for all machines
    run_cmd(f"cp -r {dotfiles_dir}/all/. {user_home}/")
    # Copy hostname-specific dotfiles (overwrites if exists)
    host_dotfiles = dotfiles_dir / hostname
    if host_dotfiles.exists():
        run_cmd(f"cp -r {host_dotfiles}/. {user_home}/")
    # Fix ownership (skip if live system - files already owned by user)
    if root:
        run_cmd(f"arch-chroot {root} chown -R {username}:{username} /home/{username}")


def set_locale(root: str = "/mnt"):
    # Uncomment en_US.UTF-8 in locale.gen
    run_cmd(f"sed -i 's/^#en_US.UTF-8/en_US.UTF-8/' {root}/etc/locale.gen")
    # Generate locales
    run_cmd(f"arch-chroot {root} locale-gen")
    # Set system locale
    run_cmd(f"echo 'LANG=en_US.UTF-8' > {root}/etc/locale.conf")


def set_timezone(root: str = "/mnt"):
    # Set timezone to UTC (can be changed in config later)
    run_cmd(f"ln -sf /usr/share/zoneinfo/UTC {root}/etc/localtime")
    # Sync hardware clock
    run_cmd(f"arch-chroot {root} hwclock --systohc")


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
        mount_commands.append(f'[ -d "{persist_path}" ] && mount --bind "{persist_path}" "{expanded_path}"')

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
