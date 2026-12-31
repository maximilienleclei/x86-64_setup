"""Registry of desktop applications that get special treatment in this setup.

One ``App`` entry is the single place that tells the build:

* which launcher commands to install into ``/usr/local/bin`` (``wrappers``),
* whether the app gets a persistent private home ``~/app/<name>`` (``app_home``),
* which packaged ``.desktop`` files to delete because our own launcher in
  ``config/home/`` replaces them (``vendor_desktop_files``),
* which of our launchers to drop on hosts where the package is not installed
  (``launcher`` + ``package``),
* whether the app's private home needs the dark Qt theme (``qt_dark_theme``).

The steps in ``build/n*`` read this table; they contain no per-app lists.
``test/test_registry.py`` checks every entry against the files in the repo.

How to add or remove an app: doc/RECIPES.md, "Add a sandboxed app".

Not listed here (handled by dedicated code, because they are host-specific or
installed together with a service): Tailscale's launchers and
services (``build/nb_setup_app_services.py``), the battery charge switch
(``build/lab_install_battery_launcher.py``), Pi and the local LLM controller
(``build/na_setup_app_wrappers.py``), and Brave web apps
(``util/brave_web_apps.py``).
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class App:
    #: Directory name under ``~/app`` and the name used in documentation.
    name: str

    #: pacman package that provides the application (repositories or a recipe: a package/<name>/ folder). The package must
    #: also be listed in ``config/base.toml``, a host TOML or
    #: ``config/emulator.toml``; this field does not install anything.
    package: str | None = None

    #: ``{command: script}``: copy the repo file ``script`` to
    #: ``/usr/local/bin/<command>`` (mode 0755) on every host.
    wrappers: dict[str, str] = field(default_factory=dict)

    #: Stem of our launcher in ``config/home/.local/share/applications`` (or a machine's ``config/host/<host>/home/...``)
    #: (``"Steam"`` for ``Steam.desktop``). Set it only for apps that are not
    #: installed on every host: the launcher is deleted wherever ``package``
    #: is missing. Requires ``package``.
    launcher: str | None = None

    #: Packaged ``/usr/share/applications`` entries to delete so that only
    #: our sandboxed launcher appears in the application menu.
    vendor_desktop_files: tuple[str, ...] = ()

    #: Create ``~/app/<name>`` during the build. (All of ``~/app`` persists
    #: across reboots; see ``persisting_dirs`` in ``config/base.toml``.)
    app_home: bool = True

    #: Write BreezeDark ``kdeglobals`` into ``~/app/<name>/.config`` for Qt
    #: apps whose private home hides the user's real KDE settings.
    qt_dark_theme: bool = False


APPS: tuple[App, ...] = (
    # The adb server's home: the key the Android devices have authorised.
    # The server runs as a sandboxed user service (config/app/Android Debug Bridge/).
    App("Android Debug Bridge", package="android-tools"),
    # Ankama's launcher, its Windows build through Proton (x86-64-setup-umu-apps): its home is its
    # prefix, ~/app/Proton/prefix/Ankama Launcher.
    App(
        "Ankama Launcher",
        package="ankama-launcher-setup",
        wrappers={"x86-64-setup-ankama-launcher": "config/app/Ankama Launcher/Ankama Launcher.sh"},
        launcher="AnkamaLauncher",
        app_home=False,
    ),
    # Blizzard's Battle.net app, its Windows build through Proton (x86-64-setup-umu-apps): its home
    # is its prefix, ~/app/Proton/prefix/Battle.net.
    App(
        "Battle.net",
        package="battle-net-setup",
        wrappers={"x86-64-setup-battle-net": "config/app/Battle.net/Battle.net.sh"},
        launcher="Battle.net",
        app_home=False,
    ),
    App(
        "Brave",
        package="brave-bin",
        wrappers={"brave": "config/app/Brave/Brave.sh"},
        launcher="Brave",
        vendor_desktop_files=("brave-browser.desktop",),
    ),
    # Claude Code and Codex are installed by their upstream installers into
    # ~/app/Claude Code and ~/app/Codex CLI (build/ne_setup_app_data.py).
    # Sign-in links open in the user's normal Brave profile: Claude's private
    # XDG directories hide the default-browser setting from xdg-open.
    App(
        "Claude Code",
        wrappers={
            "claude": "config/app/Claude Code/Claude Code.sh",
            "x86-64-setup-claude-browser": "config/app/Claude Code/Claude Code browser.sh",
        },
        app_home=False,
    ),
    App("Codex CLI", wrappers={"codex": "config/app/Codex CLI/Codex CLI.sh"}, app_home=False),
    # FortiGate SSL VPN with SAML login, on the hosts whose TOML lists
    # openfortivpn. A tray connects and disconnects (started by the menu
    # entry, not at login); the login window is sandboxed, the connection runs as
    # root through sudo.
    App(
        "Discord",
        package="discord",
        wrappers={
            "x86-64-setup-discord": "config/app/Discord/Discord.sh",
            "discord": "config/app/Discord/Discord.sh",
        },
        vendor_desktop_files=("discord.desktop",),
    ),
    App(
        "Eden",
        package="eden",
        wrappers={"x86-64-setup-eden": "config/app/lib/standalone_emulator.sh"},
        launcher="Eden",
    ),
    App(
        "Epic Games Launcher",
        package="epic-games-launcher",
        wrappers={
            "x86-64-setup-epic-games-launcher": "config/app/Epic Games Launcher/Epic Games Launcher.sh",
        },
        launcher="EpicGamesLauncher",
        vendor_desktop_files=("epic-games-launcher.desktop",),
    ),
    App(
        "FortiGate VPN",
        package="openfortivpn",
        wrappers={
            "x86-64-setup-fortivpn": "config/app/FortiGate VPN/FortiGate VPN tray.py",
            "x86-64-setup-fortivpn-signin": "config/app/FortiGate VPN/FortiGate VPN sign-in.sh",
            "x86-64-setup-fortivpn-login": "config/app/FortiGate VPN/FortiGate VPN login.py",
            "x86-64-setup-fortivpn-connect": "config/app/FortiGate VPN/FortiGate VPN connect.sh",
        },
        launcher="fortivpn",
        qt_dark_theme=True,
    ),
    # Runs in a podman container; the service exists on the desktop only
    # (build/nb_setup_app_services.py).
    App(
        "Jellyfin",
        wrappers={"x86-64-setup-jellyfin": "config/app/Jellyfin/Jellyfin.sh"},
        app_home=False,
    ),
    # legion only (config/host/legion/legion.toml): Jellyfin with Atmos passthrough.
    # The menu entry is ours: the package installs none (config/app/Jellyfin Desktop/package/jellyfin-desktop).
    App(
        "Jellyfin Desktop",
        package="jellyfin-desktop",
        wrappers={"x86-64-setup-jellyfin-desktop": "config/app/Jellyfin Desktop/Jellyfin Desktop.sh"},
        launcher="JellyfinDesktop",
    ),
    # Synced lyrics for the music library (the desktop and legion; config/app/Lavender/package/lavender).
    # Waves runs it too, for each track it saves: its data is bound into Waves's sandbox.
    App(
        "Lavender",
        package="lavender",
        wrappers={"x86-64-setup-lavender": "config/app/Lavender/Lavender.sh"},
        launcher="Lavender",
        vendor_desktop_files=("Lavender.desktop",),
    ),
    App(
        "Lichii",
        package="lichii",
        wrappers={"x86-64-setup-lichii": "config/app/lib/standalone_emulator.sh"},
        launcher="Lichii",
        vendor_desktop_files=("io.github.zortos293.lichii.desktop",),
    ),
    App(
        "Ludusavi",
        package="ludusavi",
        wrappers={"x86-64-setup-ludusavi": "config/app/Ludusavi/Ludusavi.sh"},
        launcher="Ludusavi",
        vendor_desktop_files=("com.mtkennerly.ludusavi.desktop",),
    ),
    App(
        "Nicotine+",
        package="nicotine+",
        wrappers={
            "x86-64-setup-nicotine": "config/app/Nicotine+/Nicotine+.sh",
            "nicotine": "config/app/Nicotine+/Nicotine+.sh",
        },
        launcher="Nicotine+",
        vendor_desktop_files=("org.nicotine_plus.Nicotine.desktop",),
    ),
    App(
        "Nextcloud",
        package="nextcloud-client",
        wrappers={
            "nextcloud": "config/app/Nextcloud/Nextcloud.sh",
            # Portal URL/file opener: xdg-open inside the sandboxes
            # (sandbox_url_opener_binds).
            "nextcloud-open-url": "config/app/lib/open_url.sh",
            "x86-64-setup-open-url": "config/app/lib/open_url.sh",
        },
        launcher="Nextcloud",
        vendor_desktop_files=("com.nextcloud.desktopclient.nextcloud.desktop",),
        qt_dark_theme=True,
    ),
    # Windows games through Proton without the Steam client (umu-launcher),
    # started by the Digital Play Interface; no menu entry. ~/app/Proton
    # holds the Proton builds, the per-game prefixes and umu's runtime,
    # filled during the build by config/app/Proton/setup.sh.
    App(
        "Proton",
        package="umu-launcher",
        wrappers={
            "x86-64-setup-umu": "config/app/Proton/Proton.sh",
            "x86-64-setup-umu-online": "config/app/Proton/Proton.sh",
            "x86-64-setup-proton-steam": "config/app/Proton/Proton.sh",
            "x86-64-setup-proton-steam-home": "config/app/Proton/Proton.sh",
            "x86-64-setup-umu-apps": "config/app/Proton/Proton.sh",
            # The players' controllers as Steam Input pads, in their order, for a game it starts
            "x86-64-setup-player-pads": "config/app/Proton/player_pads.py",
        },
    ),
    App(
        "Proton Pass",
        package="proton-pass",
        wrappers={"x86-64-setup-proton-pass": "config/app/Proton Pass/Proton Pass.sh"},
        launcher="ProtonPass",
        vendor_desktop_files=("proton-pass.desktop",),
    ),
    # Our launcher keeps the vendor file name (proton.vpn.app.gtk.desktop in
    # config/home/) so it overrides the packaged entry for every lookup.
    App(
        "Proton VPN",
        package="proton-vpn-gtk-app",
        wrappers={"protonvpn": "config/app/Proton VPN/Proton VPN.sh"},
        vendor_desktop_files=("proton.vpn.app.gtk.desktop",),
    ),
    # ~/app/qBittorrent is created by setup_qbittorrent (build/ne_setup_app_data.py).
    App(
        "qBittorrent",
        package="qbittorrent",
        wrappers={"x86-64-setup-qbittorrent": "config/app/qBittorrent/qBittorrent.sh"},
        app_home=False,
        qt_dark_theme=True,
    ),
    App(
        "RetroArch",
        package="retroarch",
        wrappers={"x86-64-setup-retroarch": "config/app/RetroArch/RetroArch.sh"},
        launcher="RetroArch",
        vendor_desktop_files=(
            "retroarch.desktop",
            "com.libretro.RetroArch.desktop",
        ),
    ),
    App(
        "SCRCPY",
        package="scrcpy",
        wrappers={
            "x86-64-setup-scrcpy": "config/app/SCRCPY/SCRCPY.sh",
            # Runs inside that sandbox: picks the device's best link.
            "x86-64-setup-android-screen": "config/app/SCRCPY/SCRCPY device.py",
        },
        vendor_desktop_files=("scrcpy.desktop", "scrcpy-console.desktop"),
    ),
    App(
        "ShadPS4",
        package="shadps4",
        wrappers={"x86-64-setup-shadps4": "config/app/lib/standalone_emulator.sh"},
        launcher="ShadPS4",
    ),
    App(
        "SharpEmu",
        package="sharpemu",
        wrappers={"x86-64-setup-sharpemu": "config/app/lib/standalone_emulator.sh"},
        launcher="SharpEmu",
    ),
    App(
        "Signal",
        package="signal-desktop",
        wrappers={
            "x86-64-setup-signal": "config/app/Signal/Signal.sh",
            "signal-desktop": "config/app/Signal/Signal.sh",
        },
        launcher="Signal",
        vendor_desktop_files=("signal.desktop",),
        qt_dark_theme=True,
    ),
    # Roblox. The package is Flatpak: Sober itself is only on Flathub, and its launcher installs it into
    # ~/app/Sober at its first start, then keeps it up to date.
    App(
        "Sober",
        package="flatpak",
        wrappers={"x86-64-setup-sober": "config/app/Sober/Sober.sh"},
        launcher="Sober",
    ),
    App(
        "Steam",
        package="steam",
        wrappers={"x86-64-setup-steam": "config/app/Steam/Steam.sh"},
        launcher="Steam",
        vendor_desktop_files=("steam.desktop",),
        qt_dark_theme=True,
    ),
    # ~/app/VSCodium is created by the wrapper on first launch.
    App(
        "VSCodium",
        package="vscodium",
        wrappers={"code": "config/app/VSCodium/VSCodium.sh"},
        launcher="VSCodium",
        vendor_desktop_files=(
            "vscodium.desktop", "vscodium-uri-handler.desktop", "vscodium-wayland.desktop",
        ),
        app_home=False,
    ),
    # Music from the user's TIDAL account into the library (the desktop and legion;
    # config/app/Waves/package/waves). The menu entry is ours: the package installs none.
    App(
        "Waves",
        package="waves",
        wrappers={"x86-64-setup-waves": "config/app/Waves/Waves.sh"},
        launcher="Waves",
    ),
    App(
        "WeChat",
        package="wechat",
        wrappers={
            "x86-64-setup-wechat": "config/app/WeChat/WeChat.sh",
            "wechat": "config/app/WeChat/WeChat.sh",
        },
        launcher="WeChat",
        vendor_desktop_files=("wechat.desktop",),
        qt_dark_theme=True,
    ),
)


def app_wrappers() -> dict[str, str]:
    """Return ``{command: repo script}`` for every registered wrapper."""
    return {
        command: script
        for app in APPS
        for command, script in app.wrappers.items()
    }


#: ``{old: new}`` names of ``~/app`` homes that were renamed (2026-11-29; osu! and LLM Serve on 2026-12-09).
#: build/ma_rename_app_homes.py moves each machine's folder at its next build
#: and leaves a link at the old name for the programs of the system still
#: running; the next boot removes the links (config/setup/app_homes/). Two of them
#: are merges: the tray's settings join Syncthing's home, and ``steamcmd``
#: (its home) replaces ``SteamCMD`` (an older install of the program itself).
RENAMED_APP_HOMES: dict[str, str] = {
    # First, so that llama.cpp (below) goes inside the new name (2026-12-09: Local AI, then
    # local_ai_inference for a few hours, then LLM Serve).
    "Local AI": "LLM Serve",
    "local_ai_inference": "LLM Serve",
    "adb": "Android Debug Bridge",
    "claude": "Claude Code",
    "Clip Send": "Clipboard Sync",
    "codex": "Codex CLI",
    "FortiClientVPN": "FortiClient VPN",
    "digital_play_interface": "Digital Play Interface",
    # LLM Serve holds the engine too: llama.cpp goes inside once llm is renamed.
    "llm": "LLM Serve",
    "llama.cpp": "LLM Serve/llama.cpp",
    "pi": "Pi",
    "ProtonPass": "Proton Pass",
    "ProtonVPN": "Proton VPN",
    "Scrcpy": "SCRCPY",
    "steamcmd": "SteamCMD",
    "SyncthingTray": "Syncthing",
    "osu": "osu!",
}

def app_home_names() -> list[str]:
    """Return the apps whose ``~/app/<name>`` directory the build creates."""
    return [app.name for app in APPS if app.app_home]


def qt_dark_theme_app_names() -> list[str]:
    """Return the apps that need BreezeDark ``kdeglobals`` in their home."""
    return [app.name for app in APPS if app.qt_dark_theme]


def vendor_desktop_files() -> list[str]:
    """Return every packaged ``.desktop`` file replaced by our launchers."""
    return [name for app in APPS for name in app.vendor_desktop_files]


def launcher_packages() -> dict[str, str]:
    """Return ``{launcher stem: package}`` for host-optional launchers."""
    return {
        app.launcher: app.package
        for app in APPS
        if app.launcher is not None and app.package is not None
    }


#: Packaged menu entries that are hidden from the application menu while the
#: package stays installed (its file associations and shortcuts keep working).
#: To hide another entry, add its .desktop file name here.
HIDDEN_MENU_ENTRIES: tuple[str, ...] = (
    "cmake-gui.desktop",
    "org.kde.drkonqi.coredump.gui.desktop",
    "emacs.desktop",
    "emacsclient.desktop",
    "org.kde.plasma.emojier.desktop",
    "lstopo.desktop",
    "org.kde.plasma-welcome.desktop",
    "org.kde.discover.desktop",
    "org.kde.krdc.desktop",
    "org.kde.kmenuedit.desktop",
    "org.kde.kwalletmanager.desktop",
    "kwalletmanager5-kwalletd.desktop",
    "org.kde.kwrite.desktop",
    "assistant.desktop",
    "designer.desktop",
    "linguist.desktop",
    "qdbusviewer.desktop",
    "qv4l2.desktop",
    "qvidcap.desktop",
)
