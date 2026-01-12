from pathlib import Path
from utils.shell import run_cmd

PROJECT_ROOT = Path(__file__).parent.parent


def h_configure_system_settings(hostname: str, username: str):
    enable_services()
    # Set system hostname
    run_cmd(f"echo {hostname} > /mnt/build/etc/hostname")
    set_locale()
    set_timezone()
    copy_dotfiles(username, hostname)
    # Setup maestral_qt systemd user service
    setup_maestral_service(username)


def enable_services():
    # Display manager - provides login screen
    run_cmd(f"arch-chroot /mnt/build systemctl enable sddm")
    # Network manager - provides network connectivity
    run_cmd(f"arch-chroot /mnt/build systemctl enable NetworkManager")
    # Bluetooth daemon
    run_cmd(f"arch-chroot /mnt/build systemctl enable bluetooth")


def set_locale():
    # Uncomment en_CA.UTF-8 in locale.gen
    run_cmd(f"sed -i 's/^#en_CA.UTF-8/en_CA.UTF-8/' /mnt/build/etc/locale.gen")
    # Generate locales
    run_cmd(f"arch-chroot /mnt/build locale-gen")
    # Set system locale
    run_cmd(f"echo 'LANG=en_CA.UTF-8' > /mnt/build/etc/locale.conf")


def set_timezone():
    # Set timezone to Toronto
    run_cmd(f"ln -sf /usr/share/zoneinfo/America/Toronto /mnt/build/etc/localtime")
    # Sync hardware clock
    run_cmd(f"arch-chroot /mnt/build hwclock --systohc")


def copy_dotfiles(username: str, hostname: str):
    dotfiles_dir = PROJECT_ROOT / "dotfiles"
    user_home = f"/mnt/build/home/{username}"
    # Copy dotfiles for all machines
    run_cmd(f"cp -r {dotfiles_dir}/all/. {user_home}/")
    # Copy hostname-specific dotfiles (overwrites if exists)
    host_dotfiles = dotfiles_dir / hostname
    if host_dotfiles.exists():
        run_cmd(f"cp -r {host_dotfiles}/. {user_home}/")
    # Fix ownership
    run_cmd(f"arch-chroot /mnt/build chown -R {username}:{username} /home/{username}")


def setup_maestral_service(username: str):
    """Create systemd user service for maestral_qt with bwrap sandbox."""
    # Create user systemd directory
    systemd_user_dir = f"/mnt/build/home/{username}/.config/systemd/user"
    run_cmd(f"mkdir -p {systemd_user_dir}")

    # Build bwrap command for maestral (isolated home, no special binds)
    bwrap = f"bwrap --dev-bind / / --proc /proc --bind /home/{username}/sandboxed/maestral /home/{username}"

    # Create systemd user service file
    service_content = f"""[Unit]
Description=Maestral Dropbox client with Qt GUI
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart={bwrap} /home/{username}/venv/bin/maestral_qt
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
"""

    service_path = f"{systemd_user_dir}/maestral.service"
    with open(service_path, "w") as f:
        f.write(service_content)

    # Fix ownership
    run_cmd(f"arch-chroot /mnt/build chown {username}:{username} /home/{username}/.config/systemd/user/maestral.service")
