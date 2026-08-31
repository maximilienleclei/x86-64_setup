from util.shell import build_path, write_file


def _setup_tlp(*, build_path_fn=build_path, write_file_fn=write_file) -> None:
    """Configure TLP power management for the MacBook."""
    tlp_path = build_path_fn("/etc/tlp.d/01-battery-sag-prevention.conf")
    write_file_fn(tlp_path, """# TLP Battery Sag Prevention Configuration
# Prevents high power draw that causes voltage sag on aging batteries

# CPU Settings - Aggressive power limiting on battery
# ===================================================

# CPU frequency scaling governor
CPU_SCALING_GOVERNOR_ON_AC=schedutil
CPU_SCALING_GOVERNOR_ON_BAT=powersave

# CPU energy/performance policy (HWP.EPP)
CPU_ENERGY_PERF_POLICY_ON_AC=balance_performance
CPU_ENERGY_PERF_POLICY_ON_BAT=power

# Allow turbo boost on AC, but keep battery operation at the base-clock ceiling
CPU_BOOST_ON_AC=1
CPU_BOOST_ON_BAT=0

# Limit maximum CPU frequency on battery to the i5-7360U's 2.3 GHz base clock
CPU_SCALING_MAX_FREQ_ON_AC=0
CPU_SCALING_MAX_FREQ_ON_BAT=2300000

# Battery charge threshold (applesmc-next)
# The driver does not implement a configurable restart threshold; TLP requires
# the start value to be present, so leave it at the driver's default of 0%.
# Temporarily charge to 100% (with AC connected): sudo tlp fullcharge
# Restore the configured 80% limit: sudo tlp setcharge
START_CHARGE_THRESH_BAT0=0
STOP_CHARGE_THRESH_BAT0=80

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
PCIE_ASPM_ON_AC=default
PCIE_ASPM_ON_BAT=powersupersave

# Disk Settings
# =============

# Enable MacBook mode (reduces disk writes/flushes)
DISK_IDLE_SECS_ON_AC=0
DISK_IDLE_SECS_ON_BAT=2

# NVMe power saving
AHCI_RUNTIME_PM_ON_AC=on
AHCI_RUNTIME_PM_ON_BAT=auto

# Radio Devices (WiFi, Bluetooth)
# ================================

# WiFi power saving mode
WIFI_PWR_ON_AC=off
WIFI_PWR_ON_BAT=on

# Disable Wake-on-LAN to save battery
WOL_DISABLE=Y

# USB Settings
# ============

# USB autosuspend - 1 second timeout on battery for aggressive power saving
USB_AUTOSUSPEND=1
USB_AUTOSUSPEND_DISABLE_ON_SHUTDOWN=0

# Sound Settings
# ==============

# Audio power saving
SOUND_POWER_SAVE_ON_AC=0
SOUND_POWER_SAVE_ON_BAT=1
SOUND_POWER_SAVE_CONTROLLER=Y
""")
