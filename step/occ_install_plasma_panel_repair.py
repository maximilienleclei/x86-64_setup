from config.hosts import PLASMA_PANEL_OUTPUT
from util.shell import HostName, build_path, read_project_file, write_file


def install_plasma_panel_repair(hostname: HostName) -> None:
    """Install the runtime script that repairs the Plasma taskbar panel."""
    target_output = PLASMA_PANEL_OUTPUT.get(hostname, "")
    # The shell script embeds two Plasma scripts: one that creates or moves
    # the panel and one that reports whether the panel is healthy.
    repair_script = (
        read_project_file("config/system/Plasma/x86-64-setup-plasma-panel.sh")
        .replace("@TARGET_OUTPUT@", target_output)
        .replace("@PANEL_SETUP_SCRIPT@", read_project_file("config/system/Plasma/panel-setup.js"))
        .replace("@PANEL_HEALTH_SCRIPT@", read_project_file("config/system/Plasma/panel-health.js"))
    )
    write_file(
        build_path("/usr/local/bin/x86-64-setup-plasma-panel"),
        repair_script,
        mode=0o755,
    )
