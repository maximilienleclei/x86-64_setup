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
) -> None:
    """Setup application wrappers and application-specific configurations."""
    wrappers._make_app_scripts_executable()
    wrappers._install_claude_wrapper()
    wrappers._install_codex_wrapper()
    wrappers._install_llm_wrapper()
    wrappers._install_pi_wrapper()
    wrappers._install_code_wrapper()
    wrappers._install_protonvpn_wrapper()
    services._install_tailscaled_wrapper(hostname)
    services._install_tailscale_systray(username, hostname)
    wrappers._install_nextcloud_wrapper()
    wrappers._install_sandboxed_app_wrappers()
    services._install_apollo_service(username, apollo_output_name)
    services._install_forticlient_wrapper(hostname)
    services._disable_forticlient_autostart(hostname)
    brave._install_brave_wrapper()
    brave._install_brave_policies()
    brave._install_brave_web_apps(username, hostname)
    brave._rebuild_kde_service_cache(username)
    app_data._create_app_directories(username)
    app_data._setup_retroarch(username)
    app_data._install_vscodium_extensions(username)
    app_data._setup_apollo(username)
    app_data._setup_kdeconnect(username)
    app_data._setup_ludusavi(username)
    dropbox.nd_setup_dropbox(username)
    brave._install_brave_profile_preferences(username)
    app_data._install_native_cli_tools(username)
    cleanup._remove_obsolete_emulator_desktop_files(username)
    app_data._setup_sandboxed_qt_dark_theme(username)
    app_data._setup_steam_library_dirs(username, volume_storage, main_disk_name)
    app_data._setup_qbittorrent(username, hostname)
    cleanup._remove_sandboxed_apps_dot_desktop_files()

    if hostname == "desktop":
        services._setup_jellyfin(username)
