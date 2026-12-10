from util.shell import HostName, build_path, chroot, copy_project_file, enable_unit, write_file


def setup_aoc_brightness(hostname: HostName) -> None:
    """Apply the AOC's 50 percent KDE brightness at every desktop login."""
    if hostname != "desktop":
        return

    copy_project_file(
        "config/host/desktop/x86-64-setup-aoc-brightness.sh",
        build_path("/usr/local/bin/x86-64-setup-aoc-brightness"),
        mode=0o755,
    )

    service_content = """[Unit]
Description=Set AOC monitor brightness to 50 percent
After=plasma-powerdevil.service
After=graphical-session.target
PartOf=graphical-session.target

[Service]
Type=oneshot
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%U/bus
ExecStart=/usr/local/bin/x86-64-setup-aoc-brightness
RemainAfterExit=yes
Restart=on-failure
RestartSec=10
TimeoutStartSec=90

[Install]
WantedBy=graphical-session.target
"""
    service_path = build_path(
        "/etc/systemd/user/x86-64-setup-aoc-brightness.service"
    )
    write_file(service_path, service_content)

    # graphical-session.target, not default.target: the user manager reaches
    # default.target before KWin is up, and PowerDevil started from there
    # aborts with no display to connect to.
    enable_unit(
        build_path("/etc/systemd/user"),
        "graphical-session.target",
        "x86-64-setup-aoc-brightness.service",
    )


# The desktop's screens, in KWin's units (each 2560x1440 at 200 percent): the LG at 0, the AOC at
# 1280, the BenQ at 2560. RetroArch runs through XWayland, whose window KWin first places at 0,0
# (the LG) whatever screen RetroArch asks for; its fullscreen then stays on that screen.
_AOC_POSITION = "1280,0"


def setup_retroarch_on_aoc(username: str) -> None:
    """Open RetroArch on the AOC, the desktop's screen for games: a KWin rule forcing its
    window's position there (its fullscreen follows the window)."""
    rule = {
        "Description": "RetroArch on the AOC",
        "wmclass": "retroarch",
        "wmclassmatch": "1",  # Exact
        "position": _AOC_POSITION,
        "positionrule": "2",  # Force
    }
    kwriteconfig = f"sudo -u {username} kwriteconfig6 --file kwinrulesrc"
    chroot(f"{kwriteconfig} --group General --key count 1")
    chroot(f"{kwriteconfig} --group General --key rules 1")
    for key, value in rule.items():
        chroot(f"{kwriteconfig} --group 1 --key {key} '{value}'")
