import step.oa_configure_sddm as sddm
import step.ob_configure_display as display
import step.oc_configure_plasma_panel as plasma_panel
import step.od_configure_plasma_weather as plasma_weather
import step.oe_configure_plasma_settings as plasma_settings
import step.of_configure_dolphin_places as dolphin
import step.og_configure_gamemode as gamemode
from util.shell import HostName


def o_configure_session(
    username: str,
    hostname: HostName,
    main_disk: str,
    main_partition_name: str | None,
    show_nextcloud: bool,
    default_session: str,
) -> None:
    """Configure session settings (KDE, gamescope, SDDM)."""
    plasma_panel._setup_plasma_panel_repair(hostname)
    plasma_weather._setup_weather_widget_repair(hostname)
    plasma_settings._setup_kde_settings(username, hostname)
    dolphin._setup_dolphin_places(
        username,
        main_disk,
        main_partition_name,
        show_nextcloud,
    )
    gamemode._setup_gamemode_sessions(hostname, username)
    sddm._setup_sddm_default_session(username, default_session)
    sddm._setup_sddm_autologin(username, default_session)
    display._setup_aoc_brightness(hostname)
    if hostname == "deck":
        sddm._setup_virtual_keyboard(username)
