#!/usr/bin/env bash
set -euo pipefail

if [[ "$EUID" -ne 0 ]]; then
    exec sudo "$0" "$@"
fi

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd -- "$script_dir/.." && pwd)"
output_dir="${ARCH_SETUP_ISO_OUTPUT_DIR:-$repo_root/../arch_setup_iso_output}"

# This is the dedicated Arch setup USB. Keep this as a stable by-id path;
# /dev/sdX assignments are not persistent across boots or USB reconnects.
usb_device="/dev/disk/by-id/usb-SanDisk_Cruzer_4C530001260517123301-0:0"
expected_model="Cruzer"
expected_serial="SanDisk_Cruzer_4C530001260517123301-0:0"

usage() {
    echo "Usage: $0 [--yes] [ISO_PATH]" >&2
    echo "       $0 --help" >&2
}

iso_path=""
assume_yes=false
while (($#)); do
    case "$1" in
        --help|-h)
            usage
            exit 0
            ;;
        --yes)
            assume_yes=true
            ;;
        --)
            shift
            while (($#)); do
                if [[ -n "$iso_path" ]]; then
                    echo "Only one ISO path may be supplied" >&2
                    usage
                    exit 2
                fi
                iso_path="$1"
                shift
            done
            break
            ;;
        -* )
            echo "Unknown option: $1" >&2
            usage
            exit 2
            ;;
        *)
            if [[ -n "$iso_path" ]]; then
                echo "Only one ISO path may be supplied" >&2
                usage
                exit 2
            fi
            iso_path="$1"
            ;;
    esac
    shift
done

for command_name in blockdev dd find lsblk sed sha256sum sort stat sync udevadm; do
    if ! command -v "$command_name" >/dev/null 2>&1; then
        echo "Required command not found: $command_name" >&2
        exit 1
    fi
done

if [[ -z "$iso_path" ]]; then
    iso_path="$(
        find "$output_dir" -maxdepth 1 -type f \
            -name 'archlinux-mt7927-setup-*.iso' \
            -printf '%T@ %p\n' |
            sort -nr |
            sed -n '1s/^[^ ]* //p'
    )"
fi

if [[ -z "$iso_path" || ! -f "$iso_path" ]]; then
    echo "Could not find an ISO to flash${iso_path:+: $iso_path}" >&2
    echo "Build one with: bash $script_dir/build_iso_container.sh" >&2
    exit 1
fi

checksum_path="${iso_path}.sha256"
if [[ ! -f "$checksum_path" ]]; then
    echo "Missing ISO checksum: $checksum_path" >&2
    exit 1
fi

(
    cd "$(dirname "$iso_path")"
    sha256sum -c "$(basename "$checksum_path")"
)

if [[ ! -b "$usb_device" ]]; then
    echo "Dedicated setup USB is not present: $usb_device" >&2
    exit 1
fi

device_model="$(udevadm info --query=property --name="$usb_device" | sed -n 's/^ID_MODEL=//p')"
device_serial="$(udevadm info --query=property --name="$usb_device" | sed -n 's/^ID_SERIAL=//p')"
if [[ "$device_model" != "$expected_model" || "$device_serial" != "$expected_serial" ]]; then
    echo "Refusing to flash unexpected USB device" >&2
    echo "  expected: $expected_model / $expected_serial" >&2
    echo "  detected: $device_model / $device_serial" >&2
    exit 1
fi

while read -r device_node mountpoint; do
    if [[ -n "$mountpoint" ]]; then
        echo "Refusing to flash while $device_node is mounted at $mountpoint" >&2
        exit 1
    fi
done < <(lsblk -nrpo NAME,MOUNTPOINT "$usb_device")

iso_size="$(stat -c '%s' "$iso_path")"
device_size="$(blockdev --getsize64 "$usb_device")"
if (( iso_size > device_size )); then
    echo "ISO is larger than the dedicated setup USB" >&2
    exit 1
fi

echo "ISO:    $iso_path"
echo "Target: $usb_device ($device_model, $device_serial)"
echo "This will overwrite the entire USB device."
if ! "$assume_yes"; then
    read -r -p "Type FLASH to continue: " confirmation
    if [[ "$confirmation" != FLASH ]]; then
        echo "Flash cancelled"
        exit 1
    fi
fi

dd if="$iso_path" of="$usb_device" bs=4M status=progress conv=fsync
sync
echo "USB flash completed: $usb_device"
