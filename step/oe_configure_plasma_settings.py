import step.oea_configure_plasma_basics as basics
import step.oeb_configure_plasma_weather as weather
import step.oec_configure_plasma_tray as tray
import step.oed_clean_plasma_tray as tray_cleanup
import step.oee_configure_kdeconnect_tray as kdeconnect
import step.oef_configure_plasma_launchers as launchers
from util.shell import HostName, build_path, chroot, write_file


def _setup_kde_settings(username: str, hostname: HostName) -> None:
    """Configure KDE Plasma settings through focused child modules."""
    basics._setup_plasma_basics(
        username,
        hostname,
        chroot_fn=chroot,
        build_path_fn=build_path,
        write_file_fn=write_file,
    )
    weather._setup_plasma_weather(
        build_path_fn=build_path,
        write_file_fn=write_file,
    )
    tray._setup_core_tray_visibility(
        build_path_fn=build_path,
        write_file_fn=write_file,
    )
    tray_cleanup._setup_tray_cleanup(
        hostname,
        build_path_fn=build_path,
        write_file_fn=write_file,
    )
    kdeconnect._setup_kdeconnect_tray_visibility(
        build_path_fn=build_path,
        write_file_fn=write_file,
    )
    launchers._setup_plasma_launchers(
        build_path_fn=build_path,
        write_file_fn=write_file,
    )

    # Disable Baloo file indexer (not needed, causes crashes with some PDFs).
    chroot(f"sudo -u {username} balooctl6 disable")


def _disable_idle_screen_lock(username: str) -> None:
    """Keep display blanking without locking on idle or resume."""
    basics._disable_idle_screen_lock(username, chroot_fn=chroot)
