from util.shell import build_path, copy_project_file


def setup_tlp() -> None:
    """Configure TLP power management for the MacBook."""
    copy_project_file(
        "config/Host/macbook/tlp-battery-sag-prevention.conf",
        build_path("/etc/tlp.d/01-battery-sag-prevention.conf"),
    )
