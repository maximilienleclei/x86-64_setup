#!/bin/sh
set -u

limit=80
attempt=0

while [ "$attempt" -lt 30 ]; do
    # Prefer the standard ABI when this firmware exposes an arbitrary limit.
    for target in /sys/class/power_supply/BAT*/charge_control_end_threshold; do
        [ -w "$target" ] || continue
        if printf '%s\n' "$limit" > "$target" 2>/dev/null &&
            [ "$(cat "$target" 2>/dev/null)" = "$limit" ]; then
            echo "Set Lenovo battery charge limit to ${limit}% via $target"
            exit 0
        fi
    done

    # Newer ideapad_laptop versions expose Lenovo's fixed Long Life mode as
    # charge_types (and, on some kernels, its singular compatibility alias).
    # The EC, rather than Linux, determines whether that mode stops at 60% or
    # 80% on a particular Legion firmware.
    for target in         /sys/class/power_supply/BAT*/charge_types         /sys/class/power_supply/BAT*/charge_type; do
        [ -w "$target" ] || continue
        if printf '%s\n' "Long_Life" > "$target" 2>/dev/null; then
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
        if printf '%s\n' 1 > "$target" 2>/dev/null &&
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
