#!/usr/bin/env bash
set -euo pipefail

if [[ "$EUID" -ne 0 ]]; then
    exec sudo "$0" "$@"
fi

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd -- "$script_dir/.." && pwd)"
output_dir="${X86_64_SETUP_ISO_OUTPUT_DIR:-$repo_root/../x86-64_setup_iso_output}"

# This is the dedicated x86-64_setup USB. Keep this as a stable by-id path;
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

for command_name in \
    awk blockdev chown dd find id lsblk mkdir mkfs.ext4 mount mountpoint \
    partprobe rmdir rsync sed sha256sum sort sfdisk stat sync umount udevadm \
    mktemp; do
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

minimum_data_bytes=$((128 * 1024 * 1024))
if (( device_size - iso_size < minimum_data_bytes )); then
    echo "The dedicated setup USB does not have enough room for a writable data partition" >&2
    echo "Need at least $((minimum_data_bytes / 1024 / 1024)) MiB after the ISO" >&2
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

# The ISO occupies the first partitions of the hybrid image and is mounted
# read-only by design. Add a normal writable filesystem after it so users can
# replace x86-64_setup/ without rebuilding the boot image. The ISO currently has
# two partition slots, so sfdisk appends this as partition 3.
printf ',,83\n' | sfdisk --append "$usb_device"
partprobe "$usb_device"
udevadm settle --timeout=10

data_partition="$(lsblk -nrpo NAME,TYPE "$usb_device" | awk '$2 == "part" { last = $1 } END { print last }')"
if [[ -z "$data_partition" || ! -b "$data_partition" ]]; then
    echo "Could not find the new writable data partition" >&2
    exit 1
fi

data_partition_bytes="$(blockdev --getsize64 "$data_partition")"
if (( data_partition_bytes < minimum_data_bytes )); then
    echo "The new writable data partition is smaller than expected" >&2
    exit 1
fi

mkfs.ext4 -F -L X86_64_SETUP "$data_partition"

data_mount="$(mktemp -d /run/x86-64-setup-data.XXXXXX)"
cleanup_data_mount() {
    if mountpoint -q "$data_mount"; then
        umount "$data_mount" || true
    fi
    rmdir "$data_mount" 2>/dev/null || true
}
trap cleanup_data_mount EXIT

mount "$data_partition" "$data_mount"
mkdir -p "$data_mount/x86-64_setup"
# Without the interface's personal data (game art, keys) or private/: the USB only installs
rsync -a --delete --exclude '/app/Digital Play Interface/data/' --exclude /private/ "$repo_root/" "$data_mount/x86-64_setup/"

# ext4 keeps normal Unix ownership, unlike a FAT volume. Give the copied
# checkout to the user who owns the source checkout so the GUI can edit it.
data_owner_uid="$(stat -c '%u' "$repo_root")"
data_owner_gid="$(stat -c '%g' "$repo_root")"
if [[ -n "${SUDO_USER:-}" ]] && id -u "$SUDO_USER" >/dev/null 2>&1; then
    data_owner_uid="$(id -u "$SUDO_USER")"
    data_owner_gid="$(id -g "$SUDO_USER")"
fi
chown -R "$data_owner_uid:$data_owner_gid" "$data_mount/x86-64_setup"
chown "$data_owner_uid:$data_owner_gid" "$data_mount"
sync

echo "USB flash completed: $usb_device"
