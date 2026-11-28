#!/bin/sh

set -u

if [ "$#" -ne 1 ]; then
    exit 2
fi

limit="$1"
case "$limit" in
    80|100) ;;
    *) exit 2 ;;
esac

notify() {
    title="$1"
    message="$2"

    if [ -x /usr/bin/notify-send ]; then
        /usr/bin/notify-send --app-name="Battery Charge" "$title" "$message" \
            >/dev/null 2>&1 || true
    elif [ -x /usr/bin/kdialog ]; then
        /usr/bin/kdialog --title "$title" --passivepopup "$message" 5 \
            >/dev/null 2>&1 || true
    fi
}

run_privileged() {
    if /usr/bin/sudo -n -v >/dev/null 2>&1; then
        /usr/bin/sudo -n "$0" "$limit"
        return $?
    fi

    if [ -x /usr/bin/pkexec ]; then
        /usr/bin/pkexec "$0" "$limit"
        return $?
    fi

    return 1
}

if [ "$(id -u)" -ne 0 ]; then
    if run_privileged; then
        notify "$limit% Charge" "The battery charge limit is now ${limit}%."
        exit 0
    fi

    notify "Battery charge failed" \
        "Could not apply the ${limit}% battery charge setting."
    exit 1
fi

host="$(/usr/bin/hostname 2>/dev/null || true)"

if [ "$host" = "macbook" ]; then
    if [ "$limit" = "100" ]; then
        /usr/bin/tlp fullcharge
    else
        # No threshold arguments restores the configured MacBook 80% limit.
        /usr/bin/tlp setcharge
    fi
    exit $?
fi

set_deck_limit() {
    for name_path in /sys/class/hwmon/hwmon*/name; do
        [ -r "$name_path" ] || continue
        [ "$(cat "$name_path" 2>/dev/null)" = "steamdeck_hwmon" ] || continue

        target="${name_path%/name}/max_battery_charge_level"
        [ -e "$target" ] || continue
        if printf '%s\n' "$limit" > "$target" 2>/dev/null &&
            [ "$(cat "$target" 2>/dev/null)" = "$limit" ]; then
            return 0
        fi
    done

    for target in /sys/class/power_supply/BAT*/charge_control_end_threshold; do
        [ -e "$target" ] || continue
        if printf '%s\n' "$limit" > "$target" 2>/dev/null &&
            [ "$(cat "$target" 2>/dev/null)" = "$limit" ]; then
            return 0
        fi
    done

    return 1
}

set_legion_limit() {
    for target in /sys/class/power_supply/BAT*/charge_control_end_threshold; do
        [ -e "$target" ] || continue
        if printf '%s\n' "$limit" > "$target" 2>/dev/null &&
            [ "$(cat "$target" 2>/dev/null)" = "$limit" ]; then
            return 0
        fi
    done

    if [ "$limit" = "100" ]; then
        charge_type="Standard"
    else
        charge_type="Long_Life"
    fi

    for target in \
        /sys/class/power_supply/BAT*/charge_types \
        /sys/class/power_supply/BAT*/charge_type; do
        [ -e "$target" ] || continue
        if printf '%s\n' "$charge_type" > "$target" 2>/dev/null; then
            current="$(cat "$target" 2>/dev/null)"
            case "$current" in
                Standard|*"[Standard]"*) [ "$limit" = "100" ] && return 0 ;;
                Long_Life|"Long Life"|*"[Long_Life]"*|*"[Long Life]"*)
                    [ "$limit" = "80" ] && return 0
                    ;;
            esac
        fi
    done

    if [ "$limit" = "100" ]; then
        conservation_mode=0
    else
        conservation_mode=1
    fi

    for target in /sys/bus/platform/drivers/ideapad_acpi/VPC2004:*/conservation_mode; do
        [ -e "$target" ] || continue
        if printf '%s\n' "$conservation_mode" > "$target" 2>/dev/null &&
            [ "$(cat "$target" 2>/dev/null)" = "$conservation_mode" ]; then
            return 0
        fi
    done

    return 1
}

case "$host" in
    deck)
        set_deck_limit
        ;;
    legion)
        set_legion_limit
        ;;
    *)
        exit 1
        ;;
esac
