from util.shell import build_path, copy_project_file


def _install_battery_charge_launcher() -> None:
    """Install the graphical 80%/100% battery charge switch."""
    copy_project_file(
        "app/BatteryCharge.sh",
        build_path("/usr/local/bin/arch-setup-battery-charge"),
        mode=0o755,
    )
