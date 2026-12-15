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


_RETROARCH_ON_AOC = {
    "Description": "RetroArch on the AOC",
    "wmclass": "retroarch",
    "wmclassmatch": "1",  # Exact
    "position": _AOC_POSITION,
    "positionrule": "2",  # Force
}

# The TV screensaver's pictures (config/service/tv_screensaver/tv_screensaver.py) above every other
# window, focused as they open (the next key closes them), never in the task bar or Alt+Tab.
_TV_SCREENSAVER_ABOVE = {
    "Description": "TV screensaver above everything",
    "wmclass": "x86-64-setup-tv-screensaver",  # Its Wayland app_id (APP_ID there)
    "wmclassmatch": "1",  # Exact
    "above": "true",
    "aboverule": "2",  # Force
    "fsplevel": "0",  # Focus stealing prevention: none
    "fsplevelrule": "2",
    "skiptaskbar": "true",
    "skiptaskbarrule": "2",
    "skipswitcher": "true",
    "skipswitcherrule": "2",
    "skippager": "true",
    "skippagerrule": "2",
}


def setup_kwin_rules(username: str, hostname: HostName) -> None:
    """KWin's window rules: the TV screensaver above everything (every host), and RetroArch
    opening on the AOC, the desktop's screen for games (a forced position there: its
    fullscreen follows the window)."""
    rules = [_TV_SCREENSAVER_ABOVE]
    if hostname == "desktop":
        rules.append(_RETROARCH_ON_AOC)
    kwriteconfig = f"sudo -u {username} kwriteconfig6 --file kwinrulesrc"
    chroot(f"{kwriteconfig} --group General --key count {len(rules)}")
    chroot(f"{kwriteconfig} --group General --key rules {','.join(str(n) for n in range(1, len(rules) + 1))}")
    for number, rule in enumerate(rules, start=1):
        for key, value in rule.items():
            chroot(f"{kwriteconfig} --group {number} --key {key} '{value}'")


# Legion's shortcut for the TV's picture (config/host/legion/home/.local/share/applications/), for "no signal" after a
# replug: legion's HDMI port does not notice the TV's cable come out or back in.
LEGION_RECOVER_SHORTCUT = "Meta+Shift+P"


def setup_legion_display_shortcut(username: str) -> None:
    """Bind Meta+Shift+P to `display-tv --recover`: the TV's HDMI link restarted."""
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kglobalshortcutsrc "
        "--group services --group legion-display-recover.desktop "
        f"--key _launch '{LEGION_RECOVER_SHORTCUT}'"
    )
