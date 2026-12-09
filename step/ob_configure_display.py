from util.shell import HostName, build_path, copy_project_file, enable_unit, write_file


def setup_aoc_brightness(hostname: HostName) -> None:
    """Apply the AOC's 50 percent KDE brightness at every desktop login."""
    if hostname != "desktop":
        return

    copy_project_file(
        "config/host/desktop/x86-64-setup-aoc-brightness.sh",
        build_path("/usr/local/bin/x86-64-setup-aoc-brightness"),
        mode=0o755,
    )

    service_content = """[Unit]
Description=Set AOC monitor brightness to 50 percent
After=plasma-powerdevil.service
After=graphical-session.target
PartOf=graphical-session.target

[Service]
Type=oneshot
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%U/bus
ExecStart=/usr/local/bin/x86-64-setup-aoc-brightness
RemainAfterExit=yes
Restart=on-failure
RestartSec=10
TimeoutStartSec=90

[Install]
WantedBy=graphical-session.target
"""
    service_path = build_path(
        "/etc/systemd/user/x86-64-setup-aoc-brightness.service"
    )
    write_file(service_path, service_content)

    # graphical-session.target, not default.target: the user manager reaches
    # default.target before KWin is up, and PowerDevil started from there
    # aborts with no display to connect to.
    enable_unit(
        build_path("/etc/systemd/user"),
        "graphical-session.target",
        "x86-64-setup-aoc-brightness.service",
    )
