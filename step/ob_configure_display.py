from util.shell import HostName, build_path, copy_project_file, enable_unit, write_file


def _setup_aoc_brightness(hostname: HostName) -> None:
    """Apply the AOC's 50 percent KDE brightness at every desktop login."""
    if hostname != "desktop":
        return

    copy_project_file(
        "config/desktop/arch-setup-aoc-brightness.sh",
        build_path("/usr/local/bin/arch-setup-aoc-brightness"),
        mode=0o755,
    )

    service_content = """[Unit]
Description=Set AOC monitor brightness to 50 percent
After=plasma-powerdevil.service
Wants=plasma-powerdevil.service
PartOf=graphical-session.target

[Service]
Type=oneshot
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%U/bus
ExecStart=/usr/local/bin/arch-setup-aoc-brightness
RemainAfterExit=yes
Restart=on-failure
RestartSec=10
TimeoutStartSec=90

[Install]
WantedBy=default.target
"""
    service_path = build_path(
        "/etc/systemd/user/arch-setup-aoc-brightness.service"
    )
    write_file(service_path, service_content)

    enable_unit(
        build_path("/etc/systemd/user"),
        "default.target",
        "arch-setup-aoc-brightness.service",
    )
