from util.shell import HostName, build_path, chroot, write_file

_BATTERY_LIMIT_SERVICE = "arch-setup-battery-limit.service"

_DECK_BATTERY_LIMIT_SCRIPT = """#!/bin/sh
set -u

limit=80
attempt=0

while [ "$attempt" -lt 30 ]; do
    # The Deckify kernel exposes the Deck-specific control through hwmon.
    # hwmonN is not stable, so identify the device by its name attribute.
    for name_path in /sys/class/hwmon/hwmon*/name; do
        [ -r "$name_path" ] || continue
        [ "$(cat "$name_path" 2>/dev/null)" = "steamdeck_hwmon" ] || continue

        target="${name_path%/name}/max_battery_charge_level"
        [ -w "$target" ] || continue
        if printf '%s\\n' "$limit" > "$target" 2>/dev/null &&
            [ "$(cat "$target" 2>/dev/null)" = "$limit" ]; then
            echo "Set Steam Deck battery charge limit to ${limit}%"
            exit 0
        fi
    done

    # Keep a fallback for kernels that expose the standard power-supply ABI.
    for target in /sys/class/power_supply/BAT*/charge_control_end_threshold; do
        [ -w "$target" ] || continue
        if printf '%s\\n' "$limit" > "$target" 2>/dev/null &&
            [ "$(cat "$target" 2>/dev/null)" = "$limit" ]; then
            echo "Set battery charge limit to ${limit}% via $target"
            exit 0
        fi
    done

    attempt=$((attempt + 1))
    /usr/bin/sleep 1
done

echo "Steam Deck battery charge-limit control is unavailable" >&2
exit 1
"""

_LEGION_BATTERY_LIMIT_SCRIPT = """#!/bin/sh
set -u

limit=80
attempt=0

while [ "$attempt" -lt 30 ]; do
    # Prefer the standard ABI when this firmware exposes an arbitrary limit.
    for target in /sys/class/power_supply/BAT*/charge_control_end_threshold; do
        [ -w "$target" ] || continue
        if printf '%s\\n' "$limit" > "$target" 2>/dev/null &&
            [ "$(cat "$target" 2>/dev/null)" = "$limit" ]; then
            echo "Set Lenovo battery charge limit to ${limit}% via $target"
            exit 0
        fi
    done

    # Newer ideapad_laptop versions expose Lenovo's fixed Long Life mode as
    # charge_types (and, on some kernels, its singular compatibility alias).
    # The EC, rather than Linux, determines whether that mode stops at 60% or
    # 80% on a particular Legion firmware.
    for target in \
        /sys/class/power_supply/BAT*/charge_types \
        /sys/class/power_supply/BAT*/charge_type; do
        [ -w "$target" ] || continue
        if printf '%s\\n' "Long_Life" > "$target" 2>/dev/null; then
            current="$(cat "$target" 2>/dev/null)"
            case "$current" in
                Long_Life|"Long Life"|*"[Long_Life]"*|*"[Long Life]"*)
                    echo "Enabled Lenovo Long Life battery mode; the firmware controls its fixed cap"
                    exit 0
                    ;;
            esac
        fi
    done

    # Compatibility path for ideapad_laptop versions before charge_type.
    for target in /sys/bus/platform/drivers/ideapad_acpi/VPC2004:*/conservation_mode; do
        [ -w "$target" ] || continue
        if printf '%s\\n' 1 > "$target" 2>/dev/null &&
            [ "$(cat "$target" 2>/dev/null)" = 1 ]; then
            echo "Enabled Lenovo conservation mode; the firmware controls its fixed cap"
            exit 0
        fi
    done

    attempt=$((attempt + 1))
    /usr/bin/sleep 1
done

echo "Lenovo battery charge-limit control is unavailable" >&2
exit 1
"""


def _setup_battery_charge_limit(
    hostname: HostName,
    *,
    build_path_fn=build_path,
    write_file_fn=write_file,
    chroot_fn=chroot,
) -> None:
    """Install a boot-time charge limit using each host's native interface."""
    if hostname == "deck":
        script = _DECK_BATTERY_LIMIT_SCRIPT
    elif hostname == "legion":
        script = _LEGION_BATTERY_LIMIT_SCRIPT
    else:
        return

    helper_path = build_path_fn("/usr/local/libexec/arch-setup-battery-limit")
    write_file_fn(helper_path, script, mode=0o755)

    service_path = build_path_fn(f"/etc/systemd/system/{_BATTERY_LIMIT_SERVICE}")
    write_file_fn(
        service_path,
        f"""[Unit]
Description=Apply the host-native 80% battery charge limit
After=systemd-udev-settle.service
Wants=systemd-udev-settle.service

[Service]
Type=oneshot
ExecStart=/usr/local/libexec/arch-setup-battery-limit
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
""",
    )
    chroot_fn(f"systemctl enable {_BATTERY_LIMIT_SERVICE}")
