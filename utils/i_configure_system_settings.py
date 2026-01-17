from pathlib import Path
from utils.shell import run_cmd

PROJECT_ROOT = Path(__file__).parent.parent


def h_configure_system_settings(hostname: str, username: str):
    enable_services()
    # Set system hostname
    run_cmd(f"echo {hostname} > /mnt/build/etc/hostname")
    set_locale()
    set_timezone()
    setup_io_scheduler()
    setup_cpu_scheduler(hostname)
    setup_amd_env_vars(hostname)
    copy_clean_home_files(username, hostname)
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


def setup_io_scheduler():
    """Set ADIOS I/O scheduler for NVMe drives via udev rule."""
    # Create udev rules directory if it doesn't exist
    run_cmd(f"mkdir -p /mnt/build/etc/udev/rules.d")

    # Create udev rule to set ADIOS scheduler for NVMe devices
    # KERNEL=="nvme*n*" matches nvme0n1, nvme1n1, etc.
    # ACTION=="add|change" triggers on device add or change events
    # ATTR{queue/scheduler}="adios" sets the I/O scheduler
    udev_rule = 'ACTION=="add|change", KERNEL=="nvme*n*", ATTR{queue/scheduler}="adios"\n'

    run_cmd(f"echo '{udev_rule}' > /mnt/build/etc/udev/rules.d/60-ioschedulers.conf")


def setup_cpu_scheduler(hostname: str):
    """Enable scx_lavd CPU scheduler. Desktop/deck: always on. Laptop: only when plugged in."""
    if hostname in ["desktop", "deck"]:
        # Always-on systemd service for desktop and deck
        service_content = """[Unit]
Description=scx_lavd CPU Scheduler
After=multi-user.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/bin/scxctl start --sched lavd --mode gaming
ExecStop=/usr/bin/scxctl stop

[Install]
WantedBy=multi-user.target
"""
        run_cmd(f"echo '{service_content}' > /mnt/build/etc/systemd/system/scx_scheduler.service")
        run_cmd(f"arch-chroot /mnt/build systemctl enable scx_scheduler.service")

    elif hostname == "laptop":
        # Udev rules for laptop: enable when AC plugged in, disable when unplugged
        run_cmd(f"mkdir -p /mnt/build/etc/udev/rules.d")

        # Trigger on AC power subsystem changes
        # SUBSYSTEM=="power_supply" matches AC adapter events
        # ENV{{POWER_SUPPLY_ONLINE}}=="1" means AC plugged in
        # ENV{{POWER_SUPPLY_ONLINE}}=="0" means AC unplugged
        udev_rules = '''# Enable scx_lavd when AC adapter is plugged in
SUBSYSTEM=="power_supply", ENV{POWER_SUPPLY_ONLINE}=="1", RUN+="/usr/bin/scxctl start --sched lavd --mode gaming"

# Disable scx_lavd when AC adapter is unplugged
SUBSYSTEM=="power_supply", ENV{POWER_SUPPLY_ONLINE}=="0", RUN+="/usr/bin/scxctl stop"
'''
        run_cmd(f"echo '{udev_rules}' > /mnt/build/etc/udev/rules.d/70-scx-power.rules")


def setup_amd_env_vars(hostname: str):
    """Set GPU environment variables per host: AMD-specific vars + Mesa shader cache."""
    # Create environment.d directory for system-wide environment variables
    run_cmd(f"mkdir -p /mnt/build/etc/environment.d")

    if hostname == "desktop":
        # Desktop: AMD GPU + large shader cache (100G)
        # AMD_VULKAN_ICD=RADV: Insurance to ensure RADV driver is used (already default)
        # MESA_SHADER_CACHE_MAX_SIZE=100G: Large cache for many games
        env_vars = """AMD_VULKAN_ICD=RADV
MESA_SHADER_CACHE_MAX_SIZE=100G
"""
    elif hostname == "deck":
        # Deck: AMD APU + moderate shader cache (25G)
        # AMD_VULKAN_ICD=RADV: Insurance to ensure RADV driver is used (already default)
        # MESA_SHADER_CACHE_MAX_SIZE=25G: Moderate cache for portable device
        env_vars = """AMD_VULKAN_ICD=RADV
MESA_SHADER_CACHE_MAX_SIZE=25G
"""
    elif hostname == "laptop":
        # Laptop: Intel GPU + moderate shader cache (25G)
        # MESA_SHADER_CACHE_MAX_SIZE=25G: Moderate cache for light gaming
        env_vars = """MESA_SHADER_CACHE_MAX_SIZE=25G
"""
    else:
        return

    run_cmd(f"echo '{env_vars}' > /mnt/build/etc/environment.d/10-gpu.conf")


def copy_clean_home_files(username: str, hostname: str):
    clean_home_files_dir = PROJECT_ROOT / "clean_home_files"
    user_home = f"/mnt/build/home/{username}"
    # Copy clean home files for all machines
    run_cmd(f"cp -r {clean_home_files_dir}/all/. {user_home}/")
    # Copy hostname-specific clean home files (overwrites if exists)
    host_clean_home_files = clean_home_files_dir / hostname
    if host_clean_home_files.exists():
        run_cmd(f"cp -r {host_clean_home_files}/. {user_home}/")
    # Fix ownership
    run_cmd(f"arch-chroot /mnt/build chown -R {username}:{username} /home/{username}")


def setup_maestral_service(username: str):
    """Create systemd user service for maestral_qt with bwrap sandbox."""
    # Create user systemd directory
    systemd_user_dir = f"/mnt/build/home/{username}/.config/systemd/user"
    run_cmd(f"mkdir -p {systemd_user_dir}")

    # Create systemd user service file
    service_content = f"""[Unit]
Description=Maestral Dropbox client with Qt GUI
After=plasma-core.target
PartOf=graphical-session.target

[Service]
Type=simple
ExecStart=/home/{username}/venv/bin/maestral_qt
Restart=on-failure
RestartSec=5

[Install]
WantedBy=plasma-workspace.target
"""

    service_path = f"{systemd_user_dir}/maestral.service"
    with open(service_path, "w") as f:
        f.write(service_content)

    # Fix ownership
    run_cmd(f"arch-chroot /mnt/build chown {username}:{username} /home/{username}/.config/systemd/user/maestral.service")
