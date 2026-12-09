from util.shell import (
    HostName,
    build_path,
    copy_project_file,
    enable_unit,
    remove_path,
    write_file,
)


def setup_weather_widget_repair(hostname: HostName) -> None:
    """Configure the weather applet after Plasma has created its tray child."""
    copy_project_file(
        "config/system/Plasma/x86-64-setup-weather-widget.sh",
        build_path("/usr/local/bin/x86-64-setup-weather-widget"),
        mode=0o755,
    )

    service_content = """[Unit]
Description=Configure the Plasma weather widget
After=plasma-plasmashell.service x86-64-setup-plasma-panel.service
Wants=plasma-plasmashell.service x86-64-setup-plasma-panel.service
After=graphical-session.target
PartOf=graphical-session.target

[Service]
Type=oneshot
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%U/bus
ExecStart=/usr/local/bin/x86-64-setup-weather-widget
RemainAfterExit=yes
Restart=on-failure
RestartSec=5
TimeoutStartSec=150

[Install]
WantedBy=graphical-session.target
"""
    service_path = build_path(
        "/etc/systemd/user/x86-64-setup-weather-widget.service"
    )
    write_file(service_path, service_content)

    enable_unit(
        build_path("/etc/systemd/user"),
        "graphical-session.target",
        "x86-64-setup-weather-widget.service",
    )

    # Remove a possible early-start link from an intermediate image version.
    remove_path(
        build_path(
            "/etc/systemd/user/default.target.wants/x86-64-setup-weather-widget.service"
        )
    )
