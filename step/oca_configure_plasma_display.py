from config.hosts import PLASMA_PANEL_OUTPUT
from util.shell import HostName, build_path, read_project_file, write_file


def setup_plasma_display_order(hostname: HostName) -> None:
    """Install the display-readiness gate used before Plasma starts."""
    target_output = PLASMA_PANEL_OUTPUT.get(hostname, "")
    display_ready_script = read_project_file(
        "config/system/Plasma/x86-64-setup-plasma-display-ready.sh"
    ).replace("@TARGET_OUTPUT@", target_output)
    write_file(
        build_path("/usr/local/bin/x86-64-setup-plasma-display-ready"),
        display_ready_script,
        mode=0o755,
    )

    kscreen_dropin = """[Unit]
After=plasma-kwin_wayland.service
"""
    write_file(
        build_path(
            "/etc/systemd/user/plasma-kscreen.service.d/"
            "x86-64-setup-display-order.conf"
        ),
        kscreen_dropin,
    )

    plasmashell_dropin = """[Unit]
After=plasma-kwin_wayland.service plasma-kscreen.service
Wants=plasma-kwin_wayland.service plasma-kscreen.service

[Service]
ExecStartPre=/usr/local/bin/x86-64-setup-plasma-display-ready
"""
    write_file(
        build_path(
            "/etc/systemd/user/plasma-plasmashell.service.d/"
            "x86-64-setup-display-order.conf"
        ),
        plasmashell_dropin,
    )
