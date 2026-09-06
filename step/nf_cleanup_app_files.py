from util.shell import build_path, user_home

def _remove_obsolete_emulator_desktop_files(username: str) -> None:
    """Remove custom desktop entries for emulators replaced by RetroArch."""
    apps_dir = user_home(username) / ".local/share/applications"
    for name in ["Dolphin.desktop", "DuckStation.desktop", "PCSX2.desktop", "mGBA.desktop"]:
        path = apps_dir / name
        if path.exists():
            path.unlink()


def _remove_sandboxed_apps_dot_desktop_files() -> None:
    """Remove .desktop files for apps that are launched via sandbox scripts."""
    desktop_files = [
        "codium.desktop",
        "codium-url-handler.desktop",
        "brave-browser.desktop",
        "io.mgba.mGBA.desktop",
        "org.duckstation.DuckStation.desktop",
        "dolphin-emu.desktop",
        "pcsx2.desktop",
        "retroarch.desktop",
        "com.libretro.RetroArch.desktop",
        "Cemu.desktop",
        "info.cemu.Cemu.desktop",
        "ryujinx.desktop",
        "rpcs3.desktop",
        "shadps4-qtlauncher.desktop",
        "steam.desktop",
        "com.nextcloud.desktopclient.nextcloud.desktop",
        "proton-pass.desktop",
        "proton.vpn.app.gtk.desktop",
        "signal.desktop",
        "wechat.desktop",
        "org.kde.kdeconnect.app.desktop",
        "apollo.desktop",
        "com.mtkennerly.ludusavi.desktop",
        "com.moonlight_stream.Moonlight.desktop",
        "org.nicotine_plus.Nicotine.desktop",
    ]
    for name in desktop_files:
        path = build_path(f"/usr/share/applications/{name}")
        if path.exists():
            path.unlink()
