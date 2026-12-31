"""Step n: applications.

This function is the table of contents for application setup. Per-app data
(launcher commands, app homes, replaced menu entries) lives in
``config/apps.py``; see doc/RECIPES.md, "Add a sandboxed app".
"""

from typing import TYPE_CHECKING

import build.na_setup_app_wrappers as wrappers
import build.nb_setup_app_services as services
import build.nc_setup_brave as brave
import build.ne_setup_app_data as app_data
import build.nf_cleanup_app_files as cleanup
import build.ng_install_post_install_check as post_install_check
from config.config import ProtonDriveSetup
from config.hosts import UPSCALER_UPGRADES
from util.shell import HostName

if TYPE_CHECKING:
    from config.config import VolumeStorageConfig


def n_setup_apps(
    username: str,
    hostname: HostName,
    volume_storage: list["VolumeStorageConfig"],
    proton_drive: ProtonDriveSetup | None = None,
    llm_direct_link: dict[str, str] | None = None,
) -> None:
    """Setup application wrappers and application-specific configurations."""
    wrappers.make_app_scripts_executable()
    wrappers.install_app_wrappers()
    wrappers.install_llm_wrapper()
    wrappers.install_pi_wrapper()
    services.install_tailscaled_wrapper(hostname)
    services.install_tailscale_systray(username, hostname)
    brave.install_brave_policies()
    brave.install_brave_web_apps(username, hostname)
    brave.rebuild_kde_service_cache(username)
    app_data.create_app_directories(username)
    app_data.setup_retroarch(username)
    app_data.setup_retroarch_host_presets(hostname)
    app_data.install_vscodium_extensions(username)
    app_data.setup_ludusavi(username)
    brave.install_brave_profile_preferences(username)
    app_data.install_native_cli_tools(username)
    app_data.setup_claude_code_settings(username)
    app_data.setup_proton(username)
    if hostname in UPSCALER_UPGRADES:
        app_data.setup_proton_upscalers(username, UPSCALER_UPGRADES[hostname])
    app_data.setup_sandboxed_qt_dark_theme(username)
    app_data.setup_steam_library_dirs(username, volume_storage)
    app_data.setup_qbittorrent(username, hostname)
    cleanup.remove_sandboxed_apps_dot_desktop_files()

    services.setup_proton_drive(proton_drive or ProtonDriveSetup([], []), username)
    services.setup_git_checkouts()
    services.setup_controller_close()
    services.setup_tv_screensaver()
    services.setup_backup(username)
    services.setup_forwarded_port()
    services.setup_vpn_watchdog()
    services.setup_qbittorrent_moves()
    services.setup_qbittorrent_speed()
    services.setup_steam_updates()
    services.setup_adb_server()
    services.setup_proton_pass_tray()
    services.setup_krdp_server(username, hostname)
    if hostname == "desktop":
        services.setup_retroarch_settings()
        services.setup_jellyfin(username)
        setup = proton_drive or ProtonDriveSetup([], [])
        services.setup_syncthing(username, setup.android_platforms, setup.android_platforms_chosen)
        services.setup_headscale()
        services.setup_jellyfin_proxy()
        services.setup_clipboard_sync(username)
        services.setup_pi_remote()
        services.setup_adb_tunnel()
        services.setup_media_ranking_export()
        services.setup_qbittorrent_tunnel()
    else:
        services.setup_clipboard_sync_client(username, hostname)
    # The hub is the host of the branch above: Headscale, Jellyfin, Syncthing, the
    # hubs of Clipboard Sync and Pi Remote, adb Tunnel's relay
    post_install_check.install_post_install_check(
        hostname, hub=hostname == "desktop", llm_direct_link=llm_direct_link
    )
