from util.shell import build_path, enable_unit, remove_path, write_file


def install_plasma_panel_service() -> None:
    """Install and enable the graphical-session Plasma panel repair service."""
    service_content = """[Unit]
Description=Ensure the Plasma taskbar panel is available
# This service is pulled in by graphical-session.target, so ordering it after
# that target would create a cycle and can suppress dependent repairs.
After=plasma-kscreen.service plasma-plasmashell.service
Wants=plasma-kscreen.service plasma-plasmashell.service
PartOf=graphical-session.target

[Service]
Type=oneshot
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%U/bus
ExecStart=/usr/local/bin/x86-64-setup-plasma-panel
RemainAfterExit=yes
Restart=on-failure
RestartSec=5
TimeoutStartSec=150

[Install]
WantedBy=graphical-session.target
"""
    service_path = build_path(
        "/etc/systemd/user/x86-64-setup-plasma-panel.service"
    )
    write_file(service_path, service_content)

    enable_unit(
        build_path("/etc/systemd/user"),
        "graphical-session.target",
        "x86-64-setup-plasma-panel.service",
    )

    # Older images started this service from default.target, before the
    # graphical session had imported DISPLAY/WAYLAND_DISPLAY. Remove that
    # early-start link when updating an existing installation.
    remove_path(
        build_path(
            "/etc/systemd/user/default.target.wants/x86-64-setup-plasma-panel.service"
        )
    )
