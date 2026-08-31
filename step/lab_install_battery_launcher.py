from pathlib import Path

from util.shell import build_path, write_file


def _install_battery_charge_launcher(
    *,
    build_path_fn=build_path,
    write_file_fn=write_file,
) -> None:
    """Install the graphical 80%/100% battery charge switch."""
    source_path = Path(__file__).resolve().parents[1] / "app/BatteryCharge.sh"
    launcher_path = build_path_fn("/usr/local/bin/arch-setup-battery-charge")
    write_file_fn(launcher_path, source_path.read_text(), mode=0o755)
