import logging

from util.shell import build_path, copy_project_file, enable_unit, write_file, PROJECT_ROOT

log = logging.getLogger(__name__)

def setup_sysctl_io_tuning() -> None:
    """Configure sysctl dirty page writeback for HDD-heavy workloads.

    Aggressive flushing prevents IO starvation when Steam/qBittorrent
    download to HDDs. Works alongside CachyOS default BFQ scheduler +
    ionice idle class (`io-deprioritize`, config/host/desktop/home/.local/bin).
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


def setup_ananicy_qbittorrent() -> None:
    """Keep qBittorrent's bulk I/O schedulable while it downloads.

    CachyOS ships an ananicy-cpp rule that classifies qBittorrent as
    ``BG_CPUIO`` (idle CPU and I/O priority). That is appropriate for a
    casual desktop torrent client, but it can prevent HDD-backed writes from
    draining when the client is the user's primary bulk workload. A separate
    lexically-late rule overrides the package rule and remains intact across
    ananicy-cpp and qBittorrent upgrades.
    """
    source_path = (
        PROJECT_ROOT
        / "config/system/Ananicy Cpp/99-x86-64-setup-qbittorrent.rules"
    )
    target_path = build_path(
        "/etc/ananicy.d/99-x86-64-setup-qbittorrent.rules"
    )
    write_file(target_path, source_path.read_text())


def disable_internal_bt() -> None:
    """Disable Bluetooth on the RTL8852CE combo card via udev.

    The combo card shares its PCIe bus between WiFi and BT. Heavy WiFi
    traffic (e.g. game downloads) starves the BT controller, causing audio
    drops. An external USB BT dongle (TP-Link UB500, RTL8761BU) is used instead.

    This deauthorizes the card's USB BT interface (0bda:0852), preventing
    the kernel from initializing it. WiFi (PCIe) is unaffected.
    """
    udev_rule = """# Disable Bluetooth on RTL8852CE combo card — use external USB dongle instead.
# The combo card's shared PCIe bus causes BT drops during heavy WiFi traffic.
ACTION=="add", SUBSYSTEM=="usb", ATTR{idVendor}=="0bda", ATTR{idProduct}=="0852", ATTR{authorized}="0"
"""
    udev_path = build_path("/etc/udev/rules.d/61-disable-internal-bt.rules")
    write_file(udev_path, udev_rule)


def keep_bt_dongle_awake() -> None:
    """Keep the USB Bluetooth dongle (TP-Link UB500, 2357:0604) out of USB autosuspend.

    The dongle replaces the combo card's Bluetooth (``disable_internal_bt``).
    A sleeping Bluetooth adapter is a common cause of headphone dropouts;
    the desktop is always on AC, so it stays awake.
    """
    udev_rule = """# Keep the TP-Link UB500 Bluetooth dongle awake: USB autosuspend can drop headphones.
ACTION=="add", SUBSYSTEM=="usb", ATTR{idVendor}=="2357", ATTR{idProduct}=="0604", TEST=="power/control", ATTR{power/control}="on"
"""
    udev_path = build_path("/etc/udev/rules.d/61-bt-dongle-no-autosuspend.rules")
    write_file(udev_path, udev_rule)


def setup_oddor_handbrake() -> None:
    """Make the ODDOR handbrake (1021:1888) a joystick games can use.

    Its device class says vendor-specific, so the kernel never gives its HID
    interface to usbhid, and udev doesn't take one axis and one button for a
    joystick, so the user gets no access to it. The rules fix both.
    """
    name = "65-x86-64-setup-oddor-handbrake.rules"
    write_file(
        build_path(f"/etc/udev/rules.d/{name}"),
        (PROJECT_ROOT / "config/host/desktop/udev" / name).read_text(),
    )


def setup_tailscale_proton_route() -> None:
    """Keep Tailscale's marked transport sockets inside Proton's tunnel.

    Tailscale's Linux bypass mark otherwise follows the main-table default,
    which Proton points at its kill-switch interface. A NetworkManager
    dispatcher rule sends only that mark through Proton's active route table.
    """
    source_path = (
        PROJECT_ROOT
        / "config/system/NetworkManager/dispatcher.d/90-tailscale-proton-route"
    )
    target_path = build_path(
        "/etc/NetworkManager/dispatcher.d/90-tailscale-proton-route"
    )
    write_file(target_path, source_path.read_text(), mode=0o755)


SLEEP_TARGETS = ("suspend.target", "hibernate.target", "hybrid-sleep.target", "suspend-then-hibernate.target")


def setup_bt_scan_resync() -> None:
    """After every sleep, check that legion's MT7927 still listens for paired devices, and restart it if not.

    Going to sleep the kernel drops the chip's reply to "stop page scanning", so on waking it believes
    the chip still listens and never tells it again: a paired controller can't reconnect until a reboot.
    """
    copy_project_file("config/host/legion/bluetooth-scan-resync.py",
                      build_path("/usr/local/libexec/legion-bluetooth-scan-resync"), mode=0o755)
    unit = "legion-bluetooth-scan-resync.service"
    copy_project_file(f"config/host/legion/{unit}", build_path(f"/etc/systemd/system/{unit}"), mode=0o644)
    for target in SLEEP_TARGETS:  # Its WantedBy=
        enable_unit(build_path("/etc/systemd/system"), target, unit)


def setup_wifi_powersave_off(hostname: str) -> None:
    """Keep the host's Wi-Fi out of power saving; why is in its own file.

    The desktop: packets to it wait up to ~100 ms for the card to wake
    (measured from the TV: 49 ms average instead of 9 ms), which makes
    Jellyfin's many small requests slow. legion: its MT7927 stopped passing
    traffic for hours while still associated.
    """
    source_path = (
        PROJECT_ROOT
        / f"config/host/{hostname}/NetworkManager/conf.d/90-wifi-powersave-off.conf"
    )
    target_path = build_path(
        "/etc/NetworkManager/conf.d/90-wifi-powersave-off.conf"
    )
    write_file(target_path, source_path.read_text())


def setup_rtw89_fw_fix() -> None:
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
