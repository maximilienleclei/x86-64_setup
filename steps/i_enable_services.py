from utils.shell import chroot, HostName
from utils.hosts import get_host_config


def i_enable_services(hostname: HostName) -> None:
    """Enable core systemd services."""
    host = get_host_config(hostname)

    # NTP time synchronization
    chroot("systemctl enable systemd-timesyncd")
    # Display manager - provides login screen
    chroot("systemctl enable sddm")
    # Network manager - provides network connectivity
    chroot("systemctl enable NetworkManager")
    # Bluetooth daemon
    chroot("systemctl enable bluetooth")

    # TLP power management (laptop only)
    if host.needs_tlp:
        chroot("systemctl enable tlp.service")
        # Mask systemd-rfkill services (conflicts with TLP's radio device management)
        chroot("systemctl mask systemd-rfkill.service systemd-rfkill.socket")
