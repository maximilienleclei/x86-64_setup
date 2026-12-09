import json
import logging
import shutil
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

from util.brave_web_apps import (
    BRAVE_WEB_APP_DESKTOP_PREFIX,
    BRAVE_WEB_APP_ICON_DIR,
    BRAVE_WEB_APP_ICON_THEME_DIR,
    BRAVE_WEB_APPS,
    BraveWebApp,
    desktop_entry,
    desktop_filename,
    icon_filename,
    icon_theme_filename,
    icon_theme_name,
    wayland_desktop_entry,
    wayland_desktop_filename,
    web_app_icon_url,
)
from util.shell import PROJECT_ROOT, chroot_user, write_file, build_path, user_home, HostName

logger = logging.getLogger(__name__)

_KDE_SERVICE_CACHE_LOCALE = "en_CA.UTF-8"


def install_brave_policies() -> None:
    """Install the managed Brave policies used by the sandboxed browser.

    Besides the features turned off: Brave Search as the search engine (a new
    profile's default depends on the region: Google), no password manager
    and no automatic sign-in (Proton Pass keeps the passwords), and the
    bookmarks bar on every page. Policies, not profile settings: a profile
    lost with /persist on 2026-12-01 took the ones set by hand with it.
    """
    policy_src = PROJECT_ROOT / "config/app/Brave/brave_policies.json"
    policies = json.loads(policy_src.read_text())
    policy_content = json.dumps(policies, indent=2) + "\n"
    policy_path = build_path("/etc/brave/policies/managed/20-personal-defaults.json")
    write_file(policy_path, policy_content)


def install_brave_profile_preferences(username: str) -> None:
    """Seed the user's Brave profile with the requested UI defaults."""
    defaults_src = PROJECT_ROOT / "config/app/Brave/brave_preferences.json"
    defaults = json.loads(defaults_src.read_text())
    if not isinstance(defaults, dict):
        raise ValueError(f"Brave preferences must be a JSON object: {defaults_src}")

    preferences_path = (
        user_home(username)
        / "app/Brave/.config/BraveSoftware/Brave-Browser/Default/Preferences"
    )
    if preferences_path.exists():
        try:
            preferences = json.loads(preferences_path.read_text())
        except (OSError, json.JSONDecodeError) as error:
            logger.warning(
                "Could not update Brave preferences at %s: %s",
                preferences_path,
                error,
            )
            return
        if not isinstance(preferences, dict):
            logger.warning(
                "Could not update Brave preferences at %s: top-level JSON value "
                "is not an object",
                preferences_path,
            )
            return
    else:
        preferences = {}

    for preference_name, value in defaults.items():
        _set_nested_preference(preferences, preference_name, value)

    # Chromium stores this file as compact JSON. Preserve existing preference
    # ordering and Unicode while avoiding a large pretty-print-only rewrite.
    write_file(
        preferences_path,
        json.dumps(preferences, ensure_ascii=False, separators=(",", ":")) + "\n",
    )


def _set_nested_preference(
    preferences: dict[str, object], name: str, value: object
) -> None:
    """Set a dot-delimited preference without replacing sibling settings."""
    path = name.split(".")
    parent = preferences
    for key in path[:-1]:
        child = parent.get(key)
        if not isinstance(child, dict):
            child = {}
            parent[key] = child
        parent = child
    parent[path[-1]] = value


def install_brave_web_apps(username: str, hostname: HostName) -> None:
    """Install managed Brave web-app launchers and their website icons."""
    home = user_home(username)
    applications_dir = home / ".local/share/applications"
    icon_dir = home / BRAVE_WEB_APP_ICON_DIR
    icon_theme_dir = home / BRAVE_WEB_APP_ICON_THEME_DIR
    applications_dir.mkdir(parents=True, exist_ok=True)
    icon_dir.mkdir(parents=True, exist_ok=True)
    icon_theme_dir.mkdir(parents=True, exist_ok=True)

    apps = tuple(
        app
        for app in BRAVE_WEB_APPS
        if not app.desktop_only or hostname == "desktop"
    )

    current_desktop_files = {desktop_filename(app) for app in apps}
    for path in applications_dir.glob(f"{BRAVE_WEB_APP_DESKTOP_PREFIX}*.desktop"):
        if path.name not in current_desktop_files:
            path.unlink()

    current_wayland_desktop_files = {
        wayland_desktop_filename(app) for app in apps
    }
    for path in applications_dir.glob("brave-*.desktop"):
        if path.name in current_wayland_desktop_files:
            continue
        try:
            content = path.read_text()
        except OSError:
            continue
        if "X-Arch-Setup-Brave-WebApp=" in content:
            path.unlink()

    current_icon_files = {icon_filename(app) for app in apps}
    for path in icon_dir.glob("*.png"):
        if path.name not in current_icon_files:
            path.unlink()

    current_icon_theme_files = {icon_theme_filename(app) for app in apps}
    for path in icon_theme_dir.glob(f"{BRAVE_WEB_APP_DESKTOP_PREFIX}*.png"):
        if path.name not in current_icon_theme_files:
            path.unlink()

    # Workspaces can share a product icon. Seed from every current cached
    # icon so reuse does not depend on the order of apps in the catalog.
    shared_icons = {
        (web_app_icon_url(app), app.icon_revision): icon_dir / icon_filename(app)
        for app in apps
        if (icon_dir / icon_filename(app)).is_file()
    }
    for app in apps:
        icon_path = icon_dir / icon_filename(app)
        icon_key = (web_app_icon_url(app), app.icon_revision)
        if not icon_path.is_file():
            shared_icon = shared_icons.get(icon_key)
            if shared_icon is not None:
                try:
                    shutil.copyfile(shared_icon, icon_path)
                except OSError as error:
                    logger.warning("Could not reuse web-app icon %s: %s", shared_icon, error)
            if not icon_path.is_file():
                _download_brave_web_app_icon(app, icon_path)
        if icon_path.is_file():
            shared_icons[icon_key] = icon_path

        icon_theme_path = icon_theme_dir / icon_theme_filename(app)
        icon_value = "brave-desktop"
        if icon_path.is_file():
            try:
                shutil.copyfile(icon_path, icon_theme_path)
                icon_value = icon_theme_name(app)
            except OSError as error:
                logger.warning(
                    "Could not install Brave web-app icon %s: %s",
                    icon_theme_path,
                    error,
                )
        elif icon_theme_path.exists():
            icon_theme_path.unlink()

        write_file(
            applications_dir / desktop_filename(app),
            desktop_entry(app, icon_value, no_display=not app.start_menu),
        )
        write_file(
            applications_dir / wayland_desktop_filename(app),
            wayland_desktop_entry(app, icon_value),
        )


def rebuild_kde_service_cache(username: str) -> None:
    """Refresh KDE's service cache after installing user desktop files."""
    chroot_user(
        "env "
        f"LANG={_KDE_SERVICE_CACHE_LOCALE} "
        f"LC_ALL={_KDE_SERVICE_CACHE_LOCALE} "
        "kbuildsycoca6 --noincremental",
        username,
    )


def _download_brave_web_app_icon(app: BraveWebApp, icon_path: Path) -> bool:
    """Download a web-app icon without making setup depend on the download.

    The caller only invokes this for a missing icon.  Keeping the downloaded
    file means a later setup cannot replace a user's established app icon with
    a new favicon chosen by the website.
    """
    favicon = web_app_icon_url(app)
    try:
        request = Request(favicon, headers={"User-Agent": "x86-64-setup"})
        with urlopen(request, timeout=5) as response:
            content = response.read()
            content_type = response.headers.get_content_type()
        if not content or content_type != "image/png":
            raise ValueError(f"unexpected favicon response type: {content_type}")
        icon_path.write_bytes(content)
        return True
    except (OSError, URLError, ValueError) as error:
        logger.warning("Could not download Brave web-app icon %s: %s", favicon, error)
        return False
