from util.shell import HostName, build_path, chroot, copy_project_file, write_file

_BATTERY_LIMIT_SERVICE = "x86-64-setup-battery-limit.service"

# Each host's script tries its native kernel interfaces in order of preference.
_DECK_BATTERY_LIMIT_SCRIPT = "config/system/battery/deck-battery-limit.sh"
_LEGION_BATTERY_LIMIT_SCRIPT = "config/system/battery/legion-battery-limit.sh"


def setup_battery_charge_limit(hostname: HostName) -> None:
    """Install a boot-time charge limit using each host's native interface."""
    if hostname == "deck":
        script = _DECK_BATTERY_LIMIT_SCRIPT
    elif hostname == "legion":
        script = _LEGION_BATTERY_LIMIT_SCRIPT
    else:
        return

    helper_path = build_path("/usr/local/libexec/x86-64-setup-battery-limit")
    copy_project_file(script, helper_path, mode=0o755)

    service_path = build_path(f"/etc/systemd/system/{_BATTERY_LIMIT_SERVICE}")
    write_file(
        service_path,
        """[Unit]
Description=Apply the host-native 80% battery charge limit
After=systemd-udev-settle.service
Wants=systemd-udev-settle.service

[Service]
Type=oneshot
ExecStart=/usr/local/libexec/x86-64-setup-battery-limit
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
""",
    )
    chroot(f"systemctl enable {_BATTERY_LIMIT_SERVICE}")
