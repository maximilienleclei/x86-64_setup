"""Step n: applications.

This function is the table of contents for application setup. Per-app data
(launcher commands, app homes, replaced menu entries) lives in
``config/apps.py``; see docs/RECIPES.md, "Add a sandboxed app".
"""

from typing import TYPE_CHECKING

import step.na_setup_app_wrappers as wrappers
import step.nb_setup_app_services as services
import step.nc_setup_brave as brave
import step.nd_setup_dropbox as dropbox
import step.ne_setup_app_data as app_data
import step.nf_cleanup_app_files as cleanup
from util.shell import HostName

if TYPE_CHECKING:
    from config.config import VolumeStorageConfig


def n_setup_apps(
    username: str,
    hostname: HostName,
    volume_storage: list["VolumeStorageConfig"],
    main_disk_name: str,
    apollo_output_name: str | None = None,
    proton_drive_excluded: list[str] | None = None,
) -> None:
    """Setup application wrappers and application-specific configurations."""
    wrappers.make_app_scripts_executable()
    wrappers.install_app_wrappers()
    wrappers.install_llm_wrapper()
    wrappers.install_pi_wrapper()
    services.install_tailscaled_wrapper(hostname)
    services.install_tailscale_systray(username, hostname)
    services.install_apollo_service(username, apollo_output_name)
    services.install_forticlient_wrapper(hostname)
    services.disable_forticlient_autostart(hostname)
    brave.install_brave_policies()
    brave.install_brave_web_apps(username, hostname)
    brave.rebuild_kde_service_cache(username)
    app_data.create_app_directories(username)
    app_data.setup_retroarch(username)
    app_data.install_vscodium_extensions(username)
    app_data.setup_apollo(username)
    app_data.setup_ludusavi(username)
    dropbox.nd_setup_dropbox(username)
    if hostname in ("legion", "deck", "macbook"):  # every Dropbox file online only
        dropbox.setup_dropbox_exclude_all()
    brave.install_brave_profile_preferences(username)
    app_data.install_native_cli_tools(username)
    app_data.setup_proton(username)
    app_data.setup_sandboxed_qt_dark_theme(username)
    app_data.setup_steam_library_dirs(username, volume_storage, main_disk_name)
    app_data.setup_qbittorrent(username, hostname)
    cleanup.remove_sandboxed_apps_dot_desktop_files()

    services.setup_proton_drive(proton_drive_excluded or [])
    services.setup_forwarded_port()
    services.setup_adb_server()
    if hostname == "desktop":
        services.setup_jellyfin(username)
        services.setup_syncthing(username)
        services.setup_headscale()
        services.setup_clipsend(username)
        services.setup_media_ranking_export()
    else:
        services.setup_clipsend_client(username, hostname)
