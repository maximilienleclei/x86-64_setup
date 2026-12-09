from util.shell import build_path, copy_project_file


def install_battery_charge_launcher() -> None:
    """Install the graphical 80%/100% battery charge switch."""
    copy_project_file(
        "config/system/battery/BatteryCharge.sh",
        build_path("/usr/local/bin/x86-64-setup-battery-charge"),
        mode=0o755,
    )
