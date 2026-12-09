#!/bin/sh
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
        if printf '%s\n' "$limit" > "$target" 2>/dev/null &&
            [ "$(cat "$target" 2>/dev/null)" = "$limit" ]; then
            echo "Set Steam Deck battery charge limit to ${limit}%"
            exit 0
        fi
    done

    # Keep a fallback for kernels that expose the standard power-supply ABI.
    for target in /sys/class/power_supply/BAT*/charge_control_end_threshold; do
        [ -w "$target" ] || continue
        if printf '%s\n' "$limit" > "$target" 2>/dev/null &&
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
