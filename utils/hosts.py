"""Host-specific configuration strategies.

This module centralizes all host-specific settings and behaviors,
making it easy to see what differs between machines.
"""

from dataclasses import dataclass
from typing import Protocol


class HostConfig(Protocol):
    """Protocol defining what each host configuration must provide."""

    @property
    def name(self) -> str: ...

    @property
    def gpu_env_vars(self) -> str | None: ...

    @property
    def needs_tlp(self) -> bool: ...

    @property
    def needs_audio_driver(self) -> bool: ...

    @property
    def io_scheduler_udev_rule(self) -> str | None: ...

    @property
    def sysctl_io_tuning(self) -> str | None: ...

    @property
    def needs_rtw89_fw_fix(self) -> bool: ...

    @property
    def needs_disable_internal_bt(self) -> bool: ...

    @property
    def default_session(self) -> str: ...


@dataclass(frozen=True)
class DesktopConfig:
    """Desktop: AMD Ryzen 7 7700X + RX 7700/7800 XT + 7TB HDD."""

    name: str = "desktop"
    needs_tlp: bool = False
    needs_audio_driver: bool = False
    default_session: str = "/usr/share/wayland-sessions/plasma.desktop"

    @property
    def gpu_env_vars(self) -> str:
        # AMD GPU + large shader cache (100G) for many games
        return """AMD_VULKAN_ICD=RADV
MESA_SHADER_CACHE_MAX_SIZE=100G
"""

    @property
    def io_scheduler_udev_rule(self) -> str:
        # Overrides CachyOS default /usr/lib/udev/rules.d/60-ioschedulers.rules
        # which sets BFQ for HDDs. Kyber prevents latency spikes during heavy
        # write loads (e.g., Steam downloads to HDD freezing the whole system).
        # Must use same filename (60-ioschedulers.rules) to fully replace it.
        return """# IO Scheduler overrides (replaces CachyOS defaults)
# Kyber for HDDs - prevents system freezes during heavy writes
ACTION=="add|change", KERNEL=="sd[a-z]*", ATTR{queue/rotational}=="1", ATTR{queue/scheduler}="kyber"

# SSD
ACTION=="add|change", KERNEL=="sd[a-z]*|mmcblk[0-9]*", ATTR{queue/rotational}=="0", ATTR{queue/scheduler}="mq-deadline"

# NVMe
ACTION=="add|change", KERNEL=="nvme[0-9]*", ATTR{queue/rotational}=="0", ATTR{queue/scheduler}="none"
"""

    @property
    def sysctl_io_tuning(self) -> str:
        # Aggressive dirty page flushing to prevent IO starvation when
        # Steam/qBittorrent download to HDDs. Keeps page cache small so
        # the kernel writes in frequent small batches instead of huge stalls.
        return """# Dirty page writeback tuning — prevent HDD downloads from starving IO
vm.dirty_bytes = 67108864
vm.dirty_background_bytes = 16777216
vm.dirty_expire_centisecs = 1000
vm.dirty_writeback_centisecs = 100
"""

    needs_rtw89_fw_fix: bool = True
    needs_disable_internal_bt: bool = True


@dataclass(frozen=True)
class Laptop13Config:
    """Laptop13: Intel i5-7360U + Intel iGPU + aging battery (MacBook)."""

    name: str = "laptop13"
    needs_tlp: bool = True
    needs_audio_driver: bool = True  # CS8409 driver for MacBook
    default_session: str = "/usr/share/wayland-sessions/plasma.desktop"

    @property
    def gpu_env_vars(self) -> str:
        # Intel GPU + moderate shader cache
        return """MESA_SHADER_CACHE_MAX_SIZE=25G
"""

    @property
    def io_scheduler_udev_rule(self) -> str | None:
        return None

    @property
    def sysctl_io_tuning(self) -> str | None:
        return None

    needs_rtw89_fw_fix: bool = False
    needs_disable_internal_bt: bool = False

    @property
    def tlp_config(self) -> str:
        """TLP configuration to prevent battery voltage sag on aging battery."""
        return """# TLP Battery Sag Prevention Configuration
# Prevents high power draw that causes voltage sag on aging batteries

# CPU Settings - Aggressive power limiting on battery
# ===================================================

# CPU frequency scaling governor
CPU_SCALING_GOVERNOR_ON_AC=schedutil
CPU_SCALING_GOVERNOR_ON_BAT=powersave

# CPU energy/performance policy (HWP.EPP)
CPU_ENERGY_PERF_POLICY_ON_AC=balance_performance
CPU_ENERGY_PERF_POLICY_ON_BAT=power

# Disable CPU turbo boost on battery to prevent power spikes
CPU_BOOST_ON_AC=1
CPU_BOOST_ON_BAT=0

# Limit maximum CPU frequency on battery (i5-7360U: 2.3 GHz base)
CPU_SCALING_MAX_FREQ_ON_AC=0
CPU_SCALING_MAX_FREQ_ON_BAT=2070000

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

# Enable laptop13 mode (reduces disk writes/flushes)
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

# Disable Wake-on-LAN to save power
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
"""


@dataclass(frozen=True)
class DeckConfig:
    """Steam Deck: AMD Ryzen 5 5500U APU."""

    name: str = "deck"
    needs_tlp: bool = False
    needs_audio_driver: bool = False
    default_session: str = "/usr/share/wayland-sessions/gamemode.desktop"

    @property
    def gpu_env_vars(self) -> str:
        # AMD APU + moderate shader cache
        return """AMD_VULKAN_ICD=RADV
MESA_SHADER_CACHE_MAX_SIZE=25G
"""

    @property
    def io_scheduler_udev_rule(self) -> str | None:
        return None

    @property
    def sysctl_io_tuning(self) -> str | None:
        return None

    needs_rtw89_fw_fix: bool = False
    needs_disable_internal_bt: bool = False

    @property
    def logind_config(self) -> str:
        """Configure power button to suspend instead of power off."""
        return """[Login]
HandlePowerKey=suspend
"""


# Host configuration registry
_HOST_CONFIGS: dict[str, HostConfig] = {
    "desktop": DesktopConfig(),
    "laptop13": Laptop13Config(),
    "deck": DeckConfig(),
}


def get_host_config(hostname: str) -> HostConfig:
    """Get the configuration for a specific host."""
    if hostname not in _HOST_CONFIGS:
        raise ValueError(f"Unknown hostname: {hostname}. Valid hosts: {list(_HOST_CONFIGS.keys())}")
    return _HOST_CONFIGS[hostname]
