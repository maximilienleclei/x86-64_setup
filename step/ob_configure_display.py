from util.shell import write_file, build_path, HostName

def _setup_aoc_brightness(hostname: HostName) -> None:
    """Apply the AOC's 50 percent KDE brightness at every desktop login."""
    if hostname != "desktop":
        return

    brightness_script = r'''#!/bin/bash
set -u

readonly powerdevil_service="org.kde.Solid.PowerManagement"
readonly brightness_root="/org/kde/ScreenBrightness"
readonly target_label="Q27G3XMN"
readonly target_brightness=5000

find_target_display() {
    local display_number label
    for display_number in {0..15}; do
        label="$(/usr/bin/qdbus6 "$powerdevil_service" \
            "$brightness_root/display$display_number" \
            org.kde.ScreenBrightness.Display.Label 2>/dev/null || true)"
        if [[ "$label" == "$target_label" ]]; then
            printf '%s\n' "$display_number"
            return 0
        fi
    done
    return 1
}

for attempt in {1..30}; do
    display_number="$(find_target_display || true)"
    if [[ -n "$display_number" ]]; then
        display_path="$brightness_root/display$display_number"
        if /usr/bin/qdbus6 "$powerdevil_service" "$display_path" \
            org.kde.ScreenBrightness.Display.SetBrightness \
            "$target_brightness" 0; then
            # PowerDevil can finish probing DDC/CI just after its D-Bus object
            # appears. Confirm the value after a short settling period so a
            # late probe cannot immediately restore 100 percent.
            sleep 1
            current_brightness="$(/usr/bin/qdbus6 "$powerdevil_service" \
                "$display_path" \
                org.kde.ScreenBrightness.Display.Brightness \
                2>/dev/null || true)"
            if [[ "$current_brightness" == "$target_brightness" ]]; then
                exit 0
            fi
        fi
    fi
    sleep 2
done

echo "Could not set $target_label brightness to 50 percent" >&2
exit 1
'''
    write_file(
        build_path("/usr/local/bin/arch-setup-aoc-brightness"),
        brightness_script,
        mode=0o755,
    )

    service_content = """[Unit]
Description=Set AOC monitor brightness to 50 percent
After=plasma-powerdevil.service
Wants=plasma-powerdevil.service
PartOf=graphical-session.target

[Service]
Type=oneshot
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%U/bus
ExecStart=/usr/local/bin/arch-setup-aoc-brightness
RemainAfterExit=yes
Restart=on-failure
RestartSec=10
TimeoutStartSec=90

[Install]
WantedBy=default.target
"""
    service_path = build_path(
        "/etc/systemd/user/arch-setup-aoc-brightness.service"
    )
    write_file(service_path, service_content)

    wants_dir = build_path("/etc/systemd/user/default.target.wants")
    wants_dir.mkdir(parents=True, exist_ok=True)
    symlink_path = wants_dir / "arch-setup-aoc-brightness.service"
    if symlink_path.exists() or symlink_path.is_symlink():
        symlink_path.unlink()
    symlink_path.symlink_to("../arch-setup-aoc-brightness.service")
