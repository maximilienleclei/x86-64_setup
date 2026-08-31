from util.shell import build_path, write_file


def _install_plasma_panel_service(
    *,
    build_path_fn=build_path,
    write_file_fn=write_file,
) -> None:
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
ExecStart=/usr/local/bin/arch-setup-plasma-panel
RemainAfterExit=yes
Restart=on-failure
RestartSec=5
TimeoutStartSec=150

[Install]
WantedBy=graphical-session.target
"""
    service_path = build_path_fn(
        "/etc/systemd/user/arch-setup-plasma-panel.service"
    )
    write_file_fn(service_path, service_content)

    wants_dir = build_path_fn("/etc/systemd/user/graphical-session.target.wants")
    wants_dir.mkdir(parents=True, exist_ok=True)
    symlink_path = wants_dir / "arch-setup-plasma-panel.service"
    if symlink_path.exists() or symlink_path.is_symlink():
        symlink_path.unlink()
    symlink_path.symlink_to("../arch-setup-plasma-panel.service")

    # Older images started this service from default.target, before the
    # graphical session had imported DISPLAY/WAYLAND_DISPLAY. Remove that
    # early-start link when updating an existing installation.
    legacy_symlink_path = build_path_fn(
        "/etc/systemd/user/default.target.wants/arch-setup-plasma-panel.service"
    )
    if legacy_symlink_path.exists() or legacy_symlink_path.is_symlink():
        legacy_symlink_path.unlink()
