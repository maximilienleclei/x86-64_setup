from util.shell import write_file, build_path, HostName

def _setup_gamemode_sessions(hostname: HostName, username: str) -> None:
    """Create gamescope session(s) for SDDM based on host type."""
    if hostname == "desktop":
        _setup_desktop_gamemode_sessions(username)
    elif hostname == "macbook":
        _setup_macbook_gamemode_session(username)
    elif hostname == "legion":
        _setup_legion_gamemode_session(username)
    elif hostname == "deck":
        _remove_deck_gamemode_session()


def _setup_desktop_gamemode_sessions(username: str) -> None:
    """Create two gamescope sessions for desktop: AOC (DP-1) and TV (DP-2)."""
    launcher = "/usr/local/bin/arch-setup-steam"

    # Session for AOC monitor (DP-1, 2560x1440 180Hz)
    aoc_script = f"""#!/bin/bash
# Gaming Mode (AOC) - gamescope on DP-1
gamescope -O DP-1 --hdr-enabled --adaptive-sync -- {launcher}
"""
    write_file(build_path("/usr/local/bin/gamemode-aoc"), aoc_script, mode=0o755)

    aoc_desktop = """[Desktop Entry]
Type=Application
Name=Gaming Mode (AOC)
Comment=Gamescope on AOC monitor (DP-1)
Exec=/usr/local/bin/gamemode-aoc
TryExec=/usr/local/bin/gamemode-aoc
DesktopNames=gamescope
"""
    write_file(build_path("/usr/share/wayland-sessions/gamemode-aoc.desktop"), aoc_desktop)

    # Session for Sony TV (DP-2, 3840x2160 120Hz)
    tv_script = f"""#!/bin/bash
# Gaming Mode (TV) - gamescope on DP-2
gamescope -O DP-2 --hdr-enabled --adaptive-sync -- {launcher}
"""
    write_file(build_path("/usr/local/bin/gamemode-tv"), tv_script, mode=0o755)

    tv_desktop = """[Desktop Entry]
Type=Application
Name=Gaming Mode (TV)
Comment=Gamescope on Sony TV (DP-2)
Exec=/usr/local/bin/gamemode-tv
TryExec=/usr/local/bin/gamemode-tv
DesktopNames=gamescope
"""
    write_file(build_path("/usr/share/wayland-sessions/gamemode-tv.desktop"), tv_desktop)


def _setup_macbook_gamemode_session(username: str) -> None:
    """Create gamescope session for the MacBook on its native display."""
    launcher = "/usr/local/bin/arch-setup-steam"

    gamemode_script = f"""#!/bin/bash
# Gaming Mode - gamescope on native display
gamescope -- {launcher}
"""
    write_file(build_path("/usr/local/bin/gamemode-session"), gamemode_script, mode=0o755)

    session_desktop = """[Desktop Entry]
Type=Application
Name=Gaming Mode
Comment=Gamescope gaming mode
Exec=/usr/local/bin/gamemode-session
TryExec=/usr/local/bin/gamemode-session
DesktopNames=gamescope
"""
    write_file(build_path("/usr/share/wayland-sessions/gamemode.desktop"), session_desktop)


def _setup_legion_gamemode_session(username: str) -> None:
    """Create an NVIDIA-offloaded gamescope session for the Legion."""
    launcher = "/usr/local/bin/arch-setup-steam"

    gamemode_script = f"""#!/bin/bash
# Gaming Mode - NVIDIA dGPU gamescope session
prime-run gamescope -- {launcher}
"""
    write_file(build_path("/usr/local/bin/gamemode-session"), gamemode_script, mode=0o755)

    session_desktop = """[Desktop Entry]
Type=Application
Name=Gaming Mode
Comment=Gamescope gaming mode (NVIDIA GPU)
Exec=/usr/local/bin/gamemode-session
TryExec=/usr/local/bin/gamemode-session
DesktopNames=gamescope
"""
    write_file(build_path("/usr/share/wayland-sessions/gamemode.desktop"), session_desktop)


def _remove_deck_gamemode_session() -> None:
    """Remove the Deck gamescope session from older images."""
    for path in (
        build_path("/usr/local/bin/gamemode-session"),
        build_path("/usr/share/wayland-sessions/gamemode.desktop"),
    ):
        if path.exists() or path.is_symlink():
            path.unlink()
