"""Registry of desktop applications that get special treatment in this setup.

One ``App`` entry is the single place that tells the build:

* which launcher commands to install into ``/usr/local/bin`` (``wrappers``),
* whether the app gets a persistent private home ``~/app/<name>`` (``app_home``),
* which packaged ``.desktop`` files to delete because our own launcher in
  ``home_file/`` replaces them (``vendor_desktop_files``),
* which of our launchers to drop on hosts where the package is not installed
  (``launcher`` + ``package``),
* whether the app's private home needs the dark Qt theme (``qt_dark_theme``).

The steps in ``step/n*`` read this table; they contain no per-app lists.
``tests/test_registry.py`` checks every entry against the files in the repo.

How to add or remove an app: docs/RECIPES.md, "Add a sandboxed app".

Not listed here (handled by dedicated code, because they are host-specific or
installed together with a service): FortiClient and Tailscale launchers and
services (``step/nb_setup_app_services.py``), the battery charge switch
(``step/lab_install_battery_launcher.py``), Pi and the local LLM controller
(``step/na_setup_app_wrappers.py``), and Brave web apps
(``util/brave_web_apps.py``).
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class App:
    #: Directory name under ``~/app`` and the name used in documentation.
    name: str

    #: pacman/AUR package that provides the application. The package must
    #: also be listed in ``config/base.toml``, a host TOML or
    #: ``config/emulator.toml``; this field does not install anything.
    package: str | None = None

    #: ``{command: script}``: copy the repo file ``script`` to
    #: ``/usr/local/bin/<command>`` (mode 0755) on every host.
    wrappers: dict[str, str] = field(default_factory=dict)

    #: Stem of our launcher in ``home_file/*/.local/share/applications``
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
    # The server runs as a sandboxed user service (config/adb/).
    App("adb", package="android-tools"),
    App(
        "Apollo",
        package="apollo",
        wrappers={
            "x86-64-setup-apollo": "app/Apollo.sh",
            "x86-64-setup-apollo-open-url": "app/ApolloOpenURL.sh",
        },
        launcher="Apollo",
        vendor_desktop_files=("apollo.desktop",),
    ),
    App(
        "Brave",
        package="brave-bin",
        wrappers={"brave": "app/Brave.sh"},
        launcher="Brave",
        vendor_desktop_files=("brave-browser.desktop",),
    ),
    App(
        "Cemu",
        package="cemu-bin",
        wrappers={"x86-64-setup-cemu": "app/Emulator.sh"},
        launcher="Cemu",
        vendor_desktop_files=("Cemu.desktop", "info.cemu.Cemu.desktop"),
    ),
    # Claude Code and Codex are installed by their upstream installers into
    # ~/app/claude and ~/app/codex (step/ne_setup_app_data.py).
    # Sign-in links open in the user's normal Brave profile: Claude's private
    # XDG directories hide the default-browser setting from xdg-open.
    App(
        "claude",
        wrappers={
            "claude": "app/claude.sh",
            "x86-64-setup-claude-browser": "app/DropboxBrowser.sh",
        },
        app_home=False,
    ),
    App("codex", wrappers={"codex": "app/codex.sh"}, app_home=False),
    # Dropbox runs with ~/app/Dropbox as its home; sign-in links open in the
    # user's normal Brave profile through the second command.
    App(
        "Dropbox",
        package="dropbox",
        wrappers={
            "dropbox": "app/Dropbox.sh",
            "x86-64-setup-dropbox-browser": "app/DropboxBrowser.sh",
        },
    ),
    # Only on FORTICLIENT_HOSTS; its launchers are installed by
    # step/nb_setup_app_services.py.
    App("FortiClientVPN", package="forticlient-vpn", launcher="forticlient"),
    # Runs in a podman container; the service exists on the desktop only
    # (step/nb_setup_app_services.py).
    App(
        "Jellyfin",
        wrappers={"x86-64-setup-jellyfin": "app/Jellyfin.sh"},
        app_home=False,
    ),
    App(
        "KDEConnect",
        package="kdeconnect",
        wrappers={
            "x86-64-setup-kdeconnect": "app/KDEConnect.sh",
            "kdeconnect-app": "app/KDEConnect.sh",
            "x86-64-setup-kdeconnectd": "app/KDEConnectDaemon.sh",
        },
        launcher="KDEConnect",
        vendor_desktop_files=("org.kde.kdeconnect.app.desktop",),
        qt_dark_theme=True,
    ),
    App(
        "Ludusavi",
        package="ludusavi-bin",
        wrappers={"x86-64-setup-ludusavi": "app/Ludusavi.sh"},
        launcher="Ludusavi",
        vendor_desktop_files=("com.mtkennerly.ludusavi.desktop",),
    ),
    App(
        "Moonlight",
        package="moonlight-qt",
        wrappers={
            "x86-64-setup-moonlight": "app/Moonlight.sh",
            "moonlight": "app/Moonlight.sh",
        },
        launcher="Moonlight",
        vendor_desktop_files=("com.moonlight_stream.Moonlight.desktop",),
    ),
    App(
        "Nicotine+",
        package="nicotine+",
        wrappers={
            "x86-64-setup-nicotine": "app/Nicotine+.sh",
            "nicotine": "app/Nicotine+.sh",
        },
        launcher="Nicotine+",
        vendor_desktop_files=("org.nicotine_plus.Nicotine.desktop",),
    ),
    App(
        "Nextcloud",
        package="nextcloud-client",
        wrappers={
            "nextcloud": "app/Nextcloud.sh",
            # Portal URL/file opener: xdg-open inside the sandboxes
            # (sandbox_url_opener_binds) and for Apollo.
            "nextcloud-open-url": "app/OpenURL.sh",
            "x86-64-setup-open-url": "app/OpenURL.sh",
        },
        launcher="Nextcloud",
        vendor_desktop_files=("com.nextcloud.desktopclient.nextcloud.desktop",),
        qt_dark_theme=True,
    ),
    # Windows games through Proton without the Steam client (umu-launcher),
    # started by the Digital Play Interface; no menu entry. ~/app/Proton
    # holds the Proton builds, the per-game prefixes and umu's runtime,
    # filled during the build by config/proton/setup.sh.
    App(
        "Proton",
        package="umu-launcher",
        wrappers={
            "x86-64-setup-umu": "app/Proton.sh",
            "x86-64-setup-umu-online": "app/Proton.sh",
            "x86-64-setup-proton-steam": "app/Proton.sh",
        },
    ),
    App(
        "ProtonPass",
        package="proton-pass-bin",
        wrappers={"x86-64-setup-proton-pass": "app/ProtonPass.sh"},
        launcher="ProtonPass",
        vendor_desktop_files=("proton-pass.desktop",),
    ),
    # Our launcher keeps the vendor file name (proton.vpn.app.gtk.desktop in
    # home_file/) so it overrides the packaged entry for every lookup.
    App(
        "ProtonVPN",
        package="proton-vpn-gtk-app",
        wrappers={"protonvpn": "app/ProtonVPN.sh"},
        vendor_desktop_files=("proton.vpn.app.gtk.desktop",),
    ),
    # ~/app/qBittorrent is created by setup_qbittorrent (step/ne_setup_app_data.py).
    App(
        "qBittorrent",
        package="qbittorrent",
        wrappers={"x86-64-setup-qbittorrent": "app/qBittorrent.sh"},
        app_home=False,
        qt_dark_theme=True,
    ),
    App(
        "RetroArch",
        package="retroarch",
        wrappers={"x86-64-setup-retroarch": "app/RetroArch.sh"},
        launcher="RetroArch",
        vendor_desktop_files=(
            "retroarch.desktop",
            "com.libretro.RetroArch.desktop",
        ),
    ),
    App(
        "RPCS3",
        package="rpcs3-bin",
        wrappers={"x86-64-setup-rpcs3": "app/Emulator.sh"},
        launcher="RPCS3",
        vendor_desktop_files=("rpcs3.desktop",),
    ),
    App(
        "Ryujinx",
        package="ryujinx",
        wrappers={"x86-64-setup-ryujinx": "app/Emulator.sh"},
        launcher="Ryujinx",
        vendor_desktop_files=("ryujinx.desktop",),
    ),
    App(
        "Scrcpy",
        package="scrcpy",
        wrappers={
            "x86-64-setup-scrcpy": "app/Scrcpy.sh",
            # Runs inside that sandbox: picks the device's best link.
            "x86-64-setup-android-screen": "app/AndroidScreen.py",
        },
        vendor_desktop_files=("scrcpy.desktop", "scrcpy-console.desktop"),
    ),
    App(
        "ShadPS4",
        package="shadps4-qtlauncher-pre-release-bin",
        wrappers={"x86-64-setup-shadps4": "app/Emulator.sh"},
        launcher="ShadPS4",
        vendor_desktop_files=("shadps4-qtlauncher.desktop",),
    ),
    App(
        "Signal",
        package="signal-desktop",
        wrappers={
            "x86-64-setup-signal": "app/Signal.sh",
            "signal-desktop": "app/Signal.sh",
        },
        launcher="Signal",
        vendor_desktop_files=("signal.desktop",),
        qt_dark_theme=True,
    ),
    App(
        "Steam",
        package="steam",
        wrappers={"x86-64-setup-steam": "app/Steam.sh"},
        launcher="Steam",
        vendor_desktop_files=("steam.desktop",),
        qt_dark_theme=True,
    ),
    # ~/app/VSCodium is created by the wrapper on first launch.
    App(
        "VSCodium",
        package="vscodium-bin",
        wrappers={"code": "app/VSCodium.sh"},
        launcher="VSCodium",
        vendor_desktop_files=("codium.desktop", "codium-url-handler.desktop"),
        app_home=False,
    ),
    App(
        "WeChat",
        package="wechat-bin",
        wrappers={
            "x86-64-setup-wechat": "app/WeChat.sh",
            "wechat": "app/WeChat.sh",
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
    "org.kde.kdeconnect.sms.desktop",
    "org.kde.plasma-welcome.desktop",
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
