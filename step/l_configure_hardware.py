import logging
import os
import xml.etree.ElementTree as ET

from util.shell import write_file, build_path, HostName

log = logging.getLogger(__name__)


def l_configure_hardware(hostname: HostName) -> None:
    """Configure hardware settings (TLP, sysctl IO tuning, BT/WiFi fixes, logind)."""
    _setup_sysctl_io_tuning()

    if hostname == "desktop":
        _disable_internal_bt()
        _setup_rtw89_fw_fix()
        _setup_numpad_xkb()

    if hostname == "macbook":
        _setup_tlp()
        _setup_macbook_logind()

    if hostname == "deck":
        _setup_deck_logind()


def _setup_tlp() -> None:
    """Configure TLP power management for the MacBook."""
    tlp_path = build_path("/etc/tlp.d/01-battery-sag-prevention.conf")
    write_file(tlp_path, """# TLP Battery Sag Prevention Configuration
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
""")


def _setup_macbook_logind() -> None:
    """Configure logind to shut down instead of suspend on the MacBook.

    Suspend is broken — the laptop can't wake from sleep without a hard
    power cycle, so lid close and idle actions trigger poweroff instead.
    """
    logind_dir = build_path("/etc/systemd/logind.conf.d")
    logind_dir.mkdir(parents=True, exist_ok=True)
    write_file(logind_dir / "no-sleep.conf", """[Login]
HandleSuspendKey=poweroff
HandleLidSwitch=poweroff
HandleLidSwitchExternalPower=poweroff
HandleLidSwitchDocked=ignore
IdleAction=ignore
""")


def _setup_sysctl_io_tuning() -> None:
    """Configure sysctl dirty page writeback for HDD-heavy workloads.

    Aggressive flushing prevents IO starvation when Steam/qBittorrent
    download to HDDs. Works alongside CachyOS default BFQ scheduler +
    ionice idle class (io-deprioritize script).
    Previously tried kyber scheduler for HDDs — it reduced write stalls
    but doesn't support ionice priorities, so interactive apps were still
    starved during heavy downloads.
    """
    sysctl_content = """# Dirty page writeback tuning — prevent HDD downloads from starving IO
# Complements BFQ scheduler (CachyOS default) + ionice idle class
vm.dirty_bytes = 67108864
vm.dirty_background_bytes = 16777216
vm.dirty_expire_centisecs = 1000
vm.dirty_writeback_centisecs = 100
"""
    sysctl_path = build_path("/etc/sysctl.d/90-io-writeback.conf")
    write_file(sysctl_path, sysctl_content)


def _disable_internal_bt() -> None:
    """Disable Bluetooth on the RTL8852CE combo card via udev.

    The combo card shares its PCIe bus between WiFi and BT. Heavy WiFi
    traffic (e.g. game downloads) starves the BT controller, causing audio
    drops. An external USB BT dongle is used instead.

    This deauthorizes the card's USB BT interface (0bda:0852), preventing
    the kernel from initializing it. WiFi (PCIe) is unaffected.
    """
    udev_rule = """# Disable Bluetooth on RTL8852CE combo card — use external USB dongle instead.
# The combo card's shared PCIe bus causes BT drops during heavy WiFi traffic.
ACTION=="add", SUBSYSTEM=="usb", ATTR{idVendor}=="0bda", ATTR{idProduct}=="0852", ATTR{authorized}="0"
"""
    udev_path = build_path("/etc/udev/rules.d/61-disable-internal-bt.rules")
    write_file(udev_path, udev_rule)


def _setup_rtw89_fw_fix() -> None:
    """Remove problematic rtw8852c firmware that causes BT disconnects.

    The fw-1.bin firmware has broken WiFi/BT coexistence tables that cause
    Bluetooth headphone disconnects every 1-5 minutes on the RTL8852CE combo card.
    Removing it forces fallback to the stable fw-2.bin.
    See: https://bugzilla.redhat.com/show_bug.cgi?id=2349675

    Tried and ruled out:
    - USB autosuspend udev rule for BT adapter (0bda:0852) — wrong layer
    - rtw89_core disable_ps_mode=Y modprobe config — didn't help
    - Pinning WiFi to 5 GHz band — reduced but didn't fix
    """
    bad_fw = build_path("/lib/firmware/rtw89/rtw8852c_fw-1.bin.zst")
    if bad_fw.exists():
        bad_fw.unlink()
        log.info("Removed problematic firmware: %s", bad_fw)


def _setup_numpad_xkb() -> None:
    """Add XKB variant that maps numpad keys to accented characters.

    Appends a 'numpad_accents' variant to the US symbols file and registers
    it in evdev.xml. The KDE layout is set in o_configure_session.
    """
    # /usr/share/X11/xkb is an absolute symlink (-> /usr/share/xkeyboard-config-2)
    # that escapes the build root when followed. Resolve it within the build root.
    xkb_target = os.readlink(build_path("/usr/share/X11/xkb"))
    xkb_dir = build_path(xkb_target)

    # Append variant to US symbols file
    us_symbols = xkb_dir / "symbols" / "us"
    with open(us_symbols, "a") as f:
        f.write("""
// US layout with numpad accented characters for desktop
partial xkb_symbols "numpad_accents" {
    include "us(basic)"
    key <NMLK> { [ agrave ] };
    key <KP1>  { [ idiaeresis ] };
    key <KP4>  { [ eacute ] };
    key <KP5>  { [ ecircumflex ] };
    key <KP6>  { [ egrave ] };
};
""")
    log.info("Appended numpad_accents variant to %s", us_symbols)

    # Register variant in evdev.xml so KDE recognizes it
    evdev_xml = xkb_dir / "rules" / "evdev.xml"
    tree = ET.parse(evdev_xml)
    for layout in tree.findall(".//layoutList/layout"):
        name = layout.find("configItem/name")
        if name is not None and name.text == "us":
            vlist = layout.find("variantList")
            variant = ET.SubElement(vlist, "variant")
            config = ET.SubElement(variant, "configItem")
            ET.SubElement(config, "name").text = "numpad_accents"
            ET.SubElement(config, "description").text = "English (US, with French numpad accents)"
            break
    ET.indent(tree, space="  ")
    tree.write(str(evdev_xml), xml_declaration=True, encoding="UTF-8")
    log.info("Registered numpad_accents variant in %s", evdev_xml)


def _setup_deck_logind() -> None:
    """Configure systemd-logind power button to suspend instead of power off."""
    logind_dir = build_path("/etc/systemd/logind.conf.d")
    logind_dir.mkdir(parents=True, exist_ok=True)
    write_file(logind_dir / "power-button.conf", """[Login]
HandlePowerKey=suspend
""")
