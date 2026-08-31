import step.oca_configure_plasma_display as display
import step.ocd_install_plasma_panel_service as service
import step.occ_install_plasma_panel_repair as repair
from util.shell import HostName, build_path, write_file


def _setup_plasma_panel_repair(hostname: HostName) -> None:
    """Configure Plasma display ordering and idempotent panel repair."""
    display._setup_plasma_display_order(
        hostname,
        build_path_fn=build_path,
        write_file_fn=write_file,
    )
    repair._install_plasma_panel_repair(
        hostname,
        build_path_fn=build_path,
        write_file_fn=write_file,
    )
    service._install_plasma_panel_service(
        build_path_fn=build_path,
        write_file_fn=write_file,
    )
