#!/usr/bin/env bash
set -euo pipefail

device="spi-APP000D:00"
driver="/sys/bus/spi/drivers/applespi"
device_path="/sys/bus/spi/devices/$device"

if [[ $(id -u) -ne 0 ]]; then
    printf 'Run this script with sudo: sudo %s\n' "$0" >&2
    exit 1
fi

if [[ $(cat /sys/class/dmi/id/sys_vendor 2>/dev/null || true) != "Apple Inc." ]]; then
    printf 'This does not appear to be an Apple computer. No changes made.\n' >&2
    exit 1
fi

if ! grep -q '^N: Name="Apple SPI Touchpad"$' /proc/bus/input/devices; then
    printf 'Apple SPI touchpad was not found. No changes made.\n' >&2
    exit 1
fi

if [[ ! -L "$device_path/driver" ]] ||
    [[ $(readlink -f "$device_path/driver") != "$driver" ]]; then
    printf 'The Apple SPI device is not bound to applespi. No changes made.\n' >&2
    exit 1
fi

printf '%s\n' "$device" > "$driver/unbind"
if ! printf '%s\n' "$device" > "$driver/bind"; then
    printf 'Could not rebind the device. Try rebooting to restore its keyboard and touchpad.\n' >&2
    exit 1
fi

printf 'Apple SPI keyboard and touchpad reset. Check whether the trackpad responds now.\n'
