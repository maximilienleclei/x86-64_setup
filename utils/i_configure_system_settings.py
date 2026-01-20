from pathlib import Path
from utils.shell import run_cmd

PROJECT_ROOT = Path(__file__).parent.parent


def i_configure_system_settings(hostname: str, username: str):
    enable_services(hostname)
    # Set system hostname
    run_cmd(f"echo {hostname} > /mnt/build/etc/hostname")
    set_locale()
    set_timezone()
    setup_amd_env_vars(hostname)
    setup_tlp_power_management(hostname)
    setup_io_scheduler(hostname)
    copy_clean_home_files(username, hostname)
    # Setup maestral_qt systemd user service
    setup_maestral_service(username)
    setup_kde_settings(username)
    setup_gamemode_session(username)


def enable_services(hostname: str):
    # Display manager - provides login screen
    run_cmd(f"arch-chroot /mnt/build systemctl enable sddm")
    # Network manager - provides network connectivity
    run_cmd(f"arch-chroot /mnt/build systemctl enable NetworkManager")
    # Bluetooth daemon
    run_cmd(f"arch-chroot /mnt/build systemctl enable bluetooth")
    # TLP power management for laptop only
    if hostname == "laptop":
        run_cmd(f"arch-chroot /mnt/build systemctl enable tlp.service")
        # Mask systemd-rfkill services (conflicts with TLP's radio device management)
        run_cmd(f"arch-chroot /mnt/build systemctl mask systemd-rfkill.service systemd-rfkill.socket")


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


def setup_tlp_power_management(hostname: str):
    """Configure TLP power management for laptop to prevent battery voltage sag."""
    if hostname != "laptop":
        return

    # Create TLP config directory
    run_cmd(f"mkdir -p /mnt/build/etc/tlp.d")

    # TLP configuration with aggressive battery saving to prevent voltage sag
    # This config prioritizes preventing sudden power draw spikes over performance
    tlp_config = """# TLP Battery Sag Prevention Configuration
# Prevents high power draw that causes voltage sag on aging batteries

# CPU Settings - Aggressive power limiting on battery
# ===================================================

# CPU frequency scaling governor
# AC: performance for responsiveness
# Battery: powersave to minimize power draw
CPU_SCALING_GOVERNOR_ON_AC=schedutil
CPU_SCALING_GOVERNOR_ON_BAT=powersave

# CPU energy/performance policy (HWP.EPP)
# AC: balance_performance
# Battery: power - prioritizes power saving over performance
CPU_ENERGY_PERF_POLICY_ON_AC=balance_performance
CPU_ENERGY_PERF_POLICY_ON_BAT=power

# Disable CPU turbo boost on battery to prevent power spikes
# This is CRITICAL for preventing voltage sag
CPU_BOOST_ON_AC=1
CPU_BOOST_ON_BAT=0

# Limit maximum CPU frequency on battery to reduce power draw
# 0 = no limit on AC, value in kHz on battery
# i5-7360U: 2.3 GHz base
CPU_SCALING_MAX_FREQ_ON_AC=0
CPU_SCALING_MAX_FREQ_ON_BAT=2070000
# CPU_SCALING_MAX_FREQ_ON_BAT=1380000  # 60% - conservative

# Minimum CPU frequency - allow CPU to go to lowest state on battery
CPU_SCALING_MIN_FREQ_ON_AC=0
CPU_SCALING_MIN_FREQ_ON_BAT=0

# Platform Profile (modern Intel/AMD systems)
PLATFORM_PROFILE_ON_AC=balanced
PLATFORM_PROFILE_ON_BAT=low-power

# Runtime Power Management
# ========================

# Enable aggressive runtime PM for all PCI(e) devices on battery
RUNTIME_PM_ON_AC=on
RUNTIME_PM_ON_BAT=auto

# PCI Express Active State Power Management (ASPM)
# Allows PCIe devices to enter low power states
PCIE_ASPM_ON_AC=default
PCIE_ASPM_ON_BAT=powersupersave

# Disk Settings
# =============

# Enable laptop mode (reduces disk writes/flushes)
DISK_IDLE_SECS_ON_AC=0
DISK_IDLE_SECS_ON_BAT=2

# NVMe power saving
AHCI_RUNTIME_PM_ON_AC=on
AHCI_RUNTIME_PM_ON_BAT=auto

# Radio Devices (WiFi, Bluetooth)
# ================================

# WiFi power saving mode
# AC: off for performance
# Battery: on to reduce power draw
WIFI_PWR_ON_AC=off
WIFI_PWR_ON_BAT=on

# Disable Wake-on-LAN to save power
WOL_DISABLE=Y

# USB Settings
# ============

# USB autosuspend - allows USB devices to enter low power mode when idle
# 1 second timeout on battery for aggressive power saving
USB_AUTOSUSPEND=1
USB_AUTOSUSPEND_DISABLE_ON_SHUTDOWN=0

# Sound Settings
# ==============

# Audio power saving
SOUND_POWER_SAVE_ON_AC=0
SOUND_POWER_SAVE_ON_BAT=1
SOUND_POWER_SAVE_CONTROLLER=Y

# Battery Thresholds (if supported by hardware)
# ==============================================

# Some laptops support charge thresholds to preserve battery health
# Uncomment and adjust if your laptop supports this feature
# START_CHARGE_THRESH_BAT0=75
# STOP_CHARGE_THRESH_BAT0=80
"""

    # Write TLP configuration
    run_cmd(f"cat > /mnt/build/etc/tlp.d/01-battery-sag-prevention.conf << 'EOF'\n{tlp_config}EOF")


def setup_io_scheduler(hostname: str):
    """Configure IO scheduler for HDDs to prevent latency spikes during heavy writes."""
    # Create udev rules directory
    run_cmd(f"mkdir -p /mnt/build/etc/udev/rules.d")

    # Only apply to desktop (where the 7.3TB Seagate HDD is located)
    if hostname == "desktop":
        # Udev rule to set kyber scheduler for the Seagate ST8000DM004 HDD
        # Kyber prevents latency spikes during heavy write loads (e.g., Steam downloads)
        udev_rule = """# IO Scheduler configuration for HDDs
# Set kyber scheduler for Seagate ST8000DM004 (7.3TB HDD)
# Kyber prevents latency spikes during heavy write loads (e.g., Steam downloads)

ACTION=="add|change", KERNEL=="sd[a-z]", ATTR{queue/rotational}=="1", ATTR{device/model}=="ST8000DM004-2U91", ATTR{queue/scheduler}="kyber"
"""
        run_cmd(f"cat > /mnt/build/etc/udev/rules.d/60-io-scheduler.conf << 'EOF'\n{udev_rule}EOF")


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


def setup_kde_settings(username: str):
    """Configure KDE Plasma settings."""
    # Dark mode
    run_cmd(f"arch-chroot /mnt/build sudo -u {username} kwriteconfig6 --file kdeglobals --group KDE --key LookAndFeelPackage org.kde.breezedark.desktop")
    run_cmd(f"arch-chroot /mnt/build sudo -u {username} kwriteconfig6 --file kdeglobals --group General --key ColorScheme BreezeDark")


def setup_gamemode_session(username: str):
    """Create standalone gamescope session for SDDM (Steam Deck-style gaming mode)."""

    # Create the gamemode startup script
    run_cmd(f"mkdir -p /mnt/build/usr/local/bin")

    gamemode_script = """#!/bin/bash
# Gamemode session - launches gamescope with Steam in Big Picture mode
# This runs as a standalone session (no KDE)

# Launch gamescope with Steam in gamepad UI mode
# -e: Enable Steam integration
# -f: Fullscreen mode
# --: Everything after this is the command to run inside gamescope
exec gamescope -e -f -- steam -gamepadui -steamos3 -steamdeck
"""

    run_cmd(f"cat > /mnt/build/usr/local/bin/gamemode-session << 'EOF'\n{gamemode_script}EOF")
    run_cmd(f"chmod +x /mnt/build/usr/local/bin/gamemode-session")

    # Create SDDM session file (so it appears in session selector)
    run_cmd(f"mkdir -p /mnt/build/usr/share/wayland-sessions")

    session_desktop = """[Desktop Entry]
Type=Application
Name=Gaming Mode
Comment=Steam Deck-style gaming mode with gamescope
Exec=/usr/local/bin/gamemode-session
TryExec=/usr/local/bin/gamemode-session
DesktopNames=gamescope
"""

    run_cmd(f"cat > /mnt/build/usr/share/wayland-sessions/gamemode.desktop << 'EOF'\n{session_desktop}EOF")
