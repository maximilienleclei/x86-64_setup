"""Catalog and desktop-entry rendering for Brave web applications."""

from dataclasses import dataclass
from urllib.parse import quote, urlsplit


BRAVE_WEB_APP_DESKTOP_PREFIX = "arch-setup-brave-"
BRAVE_WEB_APP_ICON_DIR = ".local/share/icons/arch-setup/brave-web-apps"
BRAVE_WEB_APP_ICON_THEME_DIR = ".local/share/icons/hicolor/128x128/apps"
BRAVE_FAVICON_SERVICE = "https://www.google.com/s2/favicons"


@dataclass(frozen=True)
class BraveWebApp:
    """A website that should be exposed as an app-mode Brave launcher."""

    app_id: str
    name: str
    description: str
    url: str
    favicon_host: str | None = None
    desktop_only: bool = False
    icon_url: str | None = None
    icon_revision: int = 1


# Amazon uses the Canadian storefront for this Canadian installation.
BRAVE_WEB_APPS = (
    BraveWebApp(
        "google-maps",
        "Google Maps",
        "Find places, get directions, and explore the world",
        "https://maps.google.com/",
    ),
    BraveWebApp(
        "proton-mail",
        "Proton Mail",
        "Secure email from Proton",
        "https://mail.proton.me/",
        "proton.me",
        icon_url="https://mail.proton.me/assets/apple-touch-icon-1024x1024.png",
        icon_revision=2,
    ),
    BraveWebApp(
        "proton-calendar",
        "Proton Calendar",
        "Private calendar and scheduling from Proton",
        "https://calendar.proton.me/",
        "proton.me",
        icon_url=(
            "https://calendar.proton.me/assets/"
            "apple-touch-icon-1024x1024.png"
        ),
        icon_revision=2,
    ),
    BraveWebApp(
        "amazon",
        "Amazon",
        "Shop online at Amazon Canada",
        "https://www.amazon.ca/",
    ),
    BraveWebApp(
        "proton-drive",
        "Proton Drive",
        "Encrypted cloud storage from Proton",
        "https://drive.proton.me/",
        "proton.me",
        icon_url="https://drive.proton.me/assets/apple-touch-icon-1024x1024.png",
        icon_revision=2,
    ),
    BraveWebApp(
        "youtube",
        "YouTube",
        "Watch and share videos",
        "https://www.youtube.com/",
    ),
    BraveWebApp(
        "microsoft-teams",
        "Microsoft Teams",
        "Meet, chat, and collaborate with Microsoft Teams",
        "https://teams.microsoft.com/",
    ),
    BraveWebApp(
        "instagram",
        "Instagram",
        "Share photos, videos, and messages",
        "https://www.instagram.com/",
    ),
    BraveWebApp(
        "facebook",
        "Facebook",
        "Connect with friends and communities",
        "https://www.facebook.com/",
    ),
    BraveWebApp(
        "x",
        "X",
        "Read and share what's happening on X",
        "https://x.com/",
    ),
    BraveWebApp(
        "bluesky",
        "Bluesky",
        "Social networking on the Bluesky network",
        "https://bsky.app/",
    ),
    BraveWebApp(
        "threads",
        "Threads",
        "Text-based conversations from Instagram",
        "https://www.threads.com/",
    ),
    BraveWebApp(
        "discord",
        "Discord",
        "Chat and hang out with communities",
        "https://discord.com/app",
    ),
    BraveWebApp(
        "tiktok",
        "TikTok",
        "Watch and share short-form videos",
        "https://www.tiktok.com/",
    ),
    BraveWebApp(
        "linkedin",
        "LinkedIn",
        "Professional networking and career opportunities",
        "https://www.linkedin.com/feed/",
    ),
    BraveWebApp(
        "reddit",
        "Reddit",
        "Communities, discussions, and links",
        "https://www.reddit.com/",
    ),
    BraveWebApp(
        "dropbox",
        "Dropbox",
        "Access files and collaborate in Dropbox",
        "https://www.dropbox.com/home",
    ),
    BraveWebApp(
        "tailscale",
        "Tailscale",
        "Manage devices and access controls in Tailscale",
        "https://console.tailscale.com/admin/machines",
    ),
    BraveWebApp(
        "chatgpt",
        "ChatGPT",
        "AI assistant for conversations and tasks",
        "https://chatgpt.com/",
    ),
    BraveWebApp(
        "ground-news",
        "Ground News",
        "Compare news coverage from across the political spectrum",
        "https://ground.news/",
    ),
    BraveWebApp(
        "google-meet",
        "Google Meet",
        "Video meetings and calls from Google",
        "https://meet.google.com/",
        icon_url=(
            "https://www.gstatic.com/images/branding/productlogos/"
            "meet_2026/v2/web-512dp/"
            "logo_meet_2026_color_1x_web_512dp.png"
        ),
        icon_revision=2,
    ),
    BraveWebApp(
        "google-docs",
        "Google Docs",
        "Create and edit online documents",
        "https://docs.google.com/document/",
        icon_url=(
            "https://www.gstatic.com/images/branding/productlogos/"
            "docs_2026/v2/web-512dp/"
            "logo_docs_2026_color_1x_web_512dp.png"
        ),
        icon_revision=2,
    ),
    BraveWebApp(
        "google-slides",
        "Google Slides",
        "Create and edit online presentations",
        "https://docs.google.com/presentation/",
        "slides.google.com",
        icon_url=(
            "https://www.gstatic.com/images/branding/productlogos/"
            "slides_2026/v2/web-512dp/"
            "logo_slides_2026_color_1x_web_512dp.png"
        ),
        icon_revision=2,
    ),
    BraveWebApp(
        "google-sheets",
        "Google Sheets",
        "Create and edit online spreadsheets",
        "https://docs.google.com/spreadsheets/",
        "sheets.google.com",
        icon_url=(
            "https://www.gstatic.com/images/branding/productlogos/"
            "sheets_2026q3/v1/web-512dp/"
            "logo_sheets_2026q3_color_1x_web_512dp.png"
        ),
        icon_revision=2,
    ),
    BraveWebApp(
        "bmo",
        "BMO",
        "Sign in to BMO online banking",
        "https://www1.bmo.com/banking/digital/ciam-mfe/login?lang=en",
        "bmo.com",
        icon_url=(
            "https://www1.bmo.com/banking/digital/assets/favicon/"
            "favicon-196x196.png"
        ),
        icon_revision=2,
    ),
    BraveWebApp(
        "centre-etudiant",
        "Centre étudiant",
        "Université de Montréal student services portal",
        "https://academique-dmz.synchro.umontreal.ca/psp/acprpr9/?cmd=login&languageCd=CFR&",
        "umontreal.ca",
    ),
    BraveWebApp(
        "rbc",
        "RBC",
        "Sign in to RBC online banking",
        "https://secure.royalbank.com/statics/login-service-ui/index#/full/signin?LANGUAGE=ENGLISH",
        "royalbank.com",
        icon_url=(
            "https://play-lh.googleusercontent.com/"
            "eXROcu_vQR_c513JZxgxeIBBa9vRr1cXEjWGFGc1E0ovFHCYU2m1kG2jPo48Nk7ZnU7S2Rlm1onYOb71kktq6A=s0"
        ),
        icon_revision=2,
    ),
    BraveWebApp(
        "steam",
        "Steam",
        "Browse the Steam store and community",
        "https://store.steampowered.com/",
    ),
    BraveWebApp(
        "whatsapp",
        "WhatsApp",
        "Private messaging and calls on WhatsApp",
        "https://web.whatsapp.com/",
        "whatsapp.com",
        icon_url=(
            "https://play-lh.googleusercontent.com/"
            "Gqxk4T0uZsDwFp07DE-508hkyvcNmgFuRwPiwTEfF7D7OzGv1FdHDzEyMxNsSBZLOJlGpe3ULvVM2RgrRAlBqA=s0"
        ),
        icon_revision=2,
    ),
    BraveWebApp(
        "wise",
        "Wise",
        "Manage international money transfers with Wise",
        "https://wise.com/login",
    ),
    BraveWebApp(
        "proton-meet",
        "Proton Meet",
        "Private video meetings from Proton",
        "https://meet.proton.me/",
        "proton.me",
        icon_url="https://meet.proton.me/assets/apple-touch-icon-1024x1024.png",
        icon_revision=2,
    ),
    BraveWebApp(
        "weather",
        "Weather",
        "Check the weather with Google Search",
        "https://www.google.com/search?q=weather&ie=UTF-8",
        "www.google.com",
    ),
    BraveWebApp(
        "jellyfin",
        "Jellyfin",
        "Watch media from the local Jellyfin server",
        "http://localhost:8096/",
        "jellyfin.org",
        True,
    ),
    BraveWebApp(
        "simexp",
        "simexp",
        "Open the simexp Slack workspace",
        "https://app.slack.com/client/T030JN299/C030JN29M",
        "slack.com",
    ),
    BraveWebApp(
        "neuromod",
        "neuromod",
        "Open the neuromod Slack workspace",
        "https://app.slack.com/client/TBD7ND51B/CBE4X967R",
        "slack.com",
    ),
    BraveWebApp(
        "mila",
        "Mila",
        "Open the Mila Slack workspace",
        "https://app.slack.com/client/T1L755RDX/C09ECQNF3T8",
        "slack.com",
    ),
)


def desktop_filename(app: BraveWebApp) -> str:
    """Return the stable filename for a managed web-app launcher."""
    return f"{BRAVE_WEB_APP_DESKTOP_PREFIX}{app.app_id}.desktop"


def desktop_id(app: BraveWebApp) -> str:
    """Return the stable desktop/application ID for a managed web app."""
    return desktop_filename(app).removesuffix(".desktop")


def wayland_app_id(app: BraveWebApp) -> str:
    """Return Brave's native Wayland app ID for a default-profile app window.

    Brave derives the app ID for ``--app=URL`` windows from the URL host,
    path, and profile name.  The managed browser always uses its Default
    profile.  Chromium represents the root path as ``/`` and Linux's app-ID
    normalization turns each slash into an underscore.
    """
    parsed_url = urlsplit(app.url)
    hostname = parsed_url.hostname
    if hostname is None:
        raise ValueError(f"Web app URL has no hostname: {app.url}")
    path = parsed_url.path or "/"
    return f"brave-{hostname}_{path.replace('/', '_')}-Default"


def wayland_desktop_filename(app: BraveWebApp) -> str:
    """Return the desktop-entry filename KWin uses for the Wayland app ID."""
    return f"{wayland_app_id(app)}.desktop"


def icon_filename(app: BraveWebApp) -> str:
    """Return the stable filename for a downloaded web-app icon."""
    revision = "" if app.icon_revision == 1 else f"-v{app.icon_revision}"
    return f"{app.app_id}{revision}.png"


def icon_theme_name(app: BraveWebApp) -> str:
    """Return the stable theme name exposed to desktop environments."""
    return desktop_id(app)


def icon_theme_filename(app: BraveWebApp) -> str:
    """Return the managed PNG filename in the hicolor icon theme."""
    return f"{icon_theme_name(app)}.png"


def favicon_url(app: BraveWebApp) -> str:
    """Return a PNG favicon URL for the website's hostname."""
    hostname = app.favicon_host or urlsplit(app.url).hostname
    if hostname is None:
        raise ValueError(f"Web app URL has no hostname: {app.url}")
    return f"{BRAVE_FAVICON_SERVICE}?sz=128&domain={quote(hostname, safe='')}"


def web_app_icon_url(app: BraveWebApp) -> str:
    """Return the configured product icon or the website favicon fallback."""
    return app.icon_url or favicon_url(app)


def desktop_entry(
    app: BraveWebApp,
    icon: str,
    *,
    no_display: bool = False,
) -> str:
    """Render a desktop entry for an app-mode Brave window."""
    app_id = wayland_app_id(app)
    no_display_entry = "NoDisplay=true\n" if no_display else ""
    return (
        "[Desktop Entry]\n"
        "Version=1.0\n"
        "Type=Application\n"
        f"Name={app.name} (Web)\n"
        "GenericName=Web App\n"
        f"Comment={app.description}\n"
        f'Exec=/usr/local/bin/brave "--app={app.url}"\n'
        f"Icon={icon}\n"
        "Terminal=false\n"
        "StartupNotify=true\n"
        f"StartupWMClass={app_id}\n"
        "Categories=Network;WebBrowser;\n"
        f"{no_display_entry}"
        f"X-Arch-Setup-Brave-WebApp={app.app_id}\n"
    )


def wayland_desktop_entry(app: BraveWebApp, icon: str) -> str:
    """Render the hidden desktop entry used for KWin's Wayland icon lookup."""
    return desktop_entry(app, icon, no_display=True)
