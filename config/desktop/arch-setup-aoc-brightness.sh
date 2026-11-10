#!/bin/bash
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
