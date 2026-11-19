import logging

from util.shell import build_path, copy_project_file, write_file, PROJECT_ROOT

log = logging.getLogger(__name__)

def setup_sysctl_io_tuning() -> None:
    """Configure sysctl dirty page writeback for HDD-heavy workloads.

    Aggressive flushing prevents IO starvation when Steam/qBittorrent
    download to HDDs. Works alongside CachyOS default BFQ scheduler +
    ionice idle class (`io-deprioritize`, home_file/desktop/.local/bin).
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
        / "config/ananicy/99-x86-64-setup-qbittorrent.rules"
    )
    target_path = build_path(
        "/etc/ananicy.d/99-x86-64-setup-qbittorrent.rules"
    )
    write_file(target_path, source_path.read_text())


def disable_internal_bt() -> None:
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


def disable_external_wifi() -> None:
    """Keep Wi-Fi on the Edimax combo dongle unmanaged while retaining Bluetooth.

    The EW-7611ULB's permanent Wi-Fi MAC identifies only its Wi-Fi interface.
    NetworkManager leaves that interface down and does not scan with it,
    while the separate Bluetooth interfaces remain available and managed.
    """
    source_path = (
        PROJECT_ROOT
        / "config/desktop/NetworkManager/61-disable-edimax-wifi.conf"
    )
    config_path = build_path(
        "/etc/NetworkManager/conf.d/61-disable-edimax-wifi.conf"
    )
    write_file(config_path, source_path.read_text())


def setup_tailscale_proton_route() -> None:
    """Keep Tailscale's marked transport sockets inside Proton's tunnel.

    Tailscale's Linux bypass mark otherwise follows the main-table default,
    which Proton points at its kill-switch interface. A NetworkManager
    dispatcher rule sends only that mark through Proton's active route table.
    """
    source_path = (
        PROJECT_ROOT
        / "config/NetworkManager/dispatcher.d/90-tailscale-proton-route"
    )
    target_path = build_path(
        "/etc/NetworkManager/dispatcher.d/90-tailscale-proton-route"
    )
    write_file(target_path, source_path.read_text(), mode=0o755)


def disable_external_autosuspend() -> None:
    """Keep the Edimax Bluetooth/Wi-Fi USB device awake on the desktop.

    USB runtime autosuspend is disabled for this exact adapter only. The
    Wi-Fi interface remains unmanaged, while Bluetooth stays responsive;
    other USB devices, including removable storage, keep their own policy.
    On this desktop, btusb must also stop enabling autosuspend at probe:
    its USB interface binds after the parent device's add rule has run.
    """
    source_path = (
        PROJECT_ROOT
        / "config/desktop/udev/63-disable-edimax-autosuspend.rules"
    )
    udev_path = build_path(
        "/etc/udev/rules.d/63-disable-edimax-autosuspend.rules"
    )
    write_file(udev_path, source_path.read_text())
    write_file(
        build_path("/etc/modprobe.d/63-edimax-bluetooth.conf"),
        "# Keep btusb probe from overriding the Edimax USB power rule.\n"
        "options btusb enable_autosuspend=0\n",
    )


def setup_classic_bluetooth() -> None:
    """Avoid the Edimax LE scan firmware hang on this headphone-only desktop."""
    copy_project_file(
        "config/desktop/bluetooth/main.conf",
        build_path("/etc/bluetooth/main.conf"),
    )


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
