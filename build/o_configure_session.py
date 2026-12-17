"""Step o: login manager and KDE Plasma session."""

import build.oa_configure_sddm as sddm
import build.ob_configure_display as display
import build.oca_configure_plasma_display as plasma_display
import build.oc_configure_plasma_panel as plasma_panel
import build.od_configure_plasma_weather as plasma_weather
import build.oe_configure_plasma_settings as plasma_settings
import build.of_configure_dolphin_places as dolphin
from util.shell import HostName


def o_configure_session(
    username: str,
    hostname: HostName,
    main_disk: str,
    main_partition_name: str | None,
    show_nextcloud: bool,
    default_session: str,
) -> None:
    """Configure session settings (KDE and SDDM)."""
    plasma_panel.setup_plasma_panel_repair(hostname)
    plasma_weather.setup_weather_widget_repair(hostname)
    plasma_settings.setup_kde_settings(username, hostname)
    dolphin.setup_dolphin_places(
        username,
        main_disk,
        main_partition_name,
        show_nextcloud,
    )
    sddm.setup_sddm_default_session(username, default_session)
    sddm.setup_sddm_autologin(username, default_session)
    display.setup_aoc_brightness(hostname)
    display.setup_kwin_rules(username, hostname)
    if hostname == "legion":
        display.setup_legion_display_shortcut(username)
        plasma_display.setup_plasma_render_loop()
    if hostname == "deck":
        sddm.setup_virtual_keyboard(username)
