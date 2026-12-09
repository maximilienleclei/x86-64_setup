#!/usr/bin/env bash
set -euo pipefail

if [[ "$EUID" -ne 0 ]]; then
    exec sudo "$0" "$@"
fi

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd -- "$script_dir/../.." && pwd)"
# shellcheck source=build/install/output_dir.sh
source "$script_dir/output_dir.sh"
output_dir="$(iso_output_dir)"

# This is the dedicated x86-64_setup USB. Keep this as a stable by-id path;
# /dev/sdX assignments are not persistent across boots or USB reconnects.
usb_device="/dev/disk/by-id/usb-SanDisk_Cruzer_4C530001260517123301-0:0"
expected_model="Cruzer"
expected_serial="SanDisk_Cruzer_4C530001260517123301-0:0"

usage() {
    echo "Usage: $0 [--yes] [--commit REV] [ISO_PATH]" >&2
    echo "  --commit REV  the repository's commit to put on the USB (default:" >&2
    echo "                origin/main); with an older ISO, brings a previous USB back" >&2
    echo "       $0 --help" >&2
}

iso_path=""
assume_yes=false
wanted_commit="origin/main"
while (($#)); do
    case "$1" in
        --help|-h)
            usage
            exit 0
            ;;
        --yes)
            assume_yes=true
            ;;
        --commit)
            if (($# < 2)); then
                echo "--commit needs a revision" >&2
                usage
                exit 2
            fi
            wanted_commit="$2"
            shift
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
    awk blockdev chown date dd find git id lsblk mkfs.ext4 mount mountpoint \
    partprobe rmdir sed sha256sum sort sfdisk stat sync umount \
    udevadm mktemp; do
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

# The USB is written from the repository's origin/main, not from the files
# of this checkout: Proton Drive may not have brought them all yet.
run_as_owner() {
    if [[ -n "${SUDO_USER:-}" ]] && id -u "$SUDO_USER" >/dev/null 2>&1; then
        sudo -H -u "$SUDO_USER" "$@"
    else
        "$@"
    fi
}
if ! run_as_owner git -C "$repo_root" fetch --quiet origin; then
    echo "Could not fetch origin: the USB would get an old repository" >&2
    exit 1
fi
repo_git=(git -c safe.directory='*' -C "$repo_root")
if ! commit="$("${repo_git[@]}" rev-parse --verify --quiet "$wanted_commit^{commit}")"; then
    echo "Not a commit of the repository: $wanted_commit" >&2
    exit 1
fi
# Only what origin/main holds: the USB's clone gets nothing else
if ! "${repo_git[@]}" merge-base --is-ancestor "$commit" origin/main; then
    echo "$wanted_commit is not part of origin/main" >&2
    exit 1
fi
origin_url="$("${repo_git[@]}" remote get-url origin)"

echo "ISO:    $iso_path"
echo "Repo:   $("${repo_git[@]}" log -1 --format='%h %s' "$commit")"
echo "Target: $usb_device ($device_model, $device_serial)"
echo "This will overwrite the entire USB device."
if ! "$assume_yes"; then
    read -r -p "Type FLASH to continue: " confirmation
    if [[ "$confirmation" != FLASH ]]; then
        echo "Flash cancelled"
        exit 1
    fi
fi

# No image of the USB being replaced is kept: all of it is the ISO and a clone
# of a commit, both kept. The ISO's .flashed file notes the commits it was
# flashed with; the previous ISO (build_iso.sh keeps two) and its commit give
# the previous USB back:
#   sudo bash build/install/flash_iso.sh --commit <commit> <previous ISO>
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
usb_repo="$data_mount/x86-64_setup"
# A clone has none of the git-ignored files: no private/, no personal data of
# the Digital Play Interface, and no private/secrets/. A fresh install asks for its
# passwords and skips what needs a secret; Proton Drive then brings private/secrets/
# into the installed checkout and the first `build.py update` adds the rest.
# A lost USB gives away nothing.
git -c safe.directory='*' clone --quiet --no-hardlinks "$repo_root" "$usb_repo"
git -C "$usb_repo" fetch --quiet "$repo_root" refs/remotes/origin/main
git -C "$usb_repo" checkout --quiet -B main "$commit"
git -C "$usb_repo" remote set-url origin "$origin_url"
git -C "$usb_repo" update-ref refs/remotes/origin/main "$commit"
git -C "$usb_repo" branch --quiet --set-upstream-to=origin/main main

# ext4 keeps normal Unix ownership, unlike a FAT volume. Give the copied
# checkout to the user who owns the source checkout so the GUI can edit it.
data_owner_uid="$(stat -c '%u' "$repo_root")"
data_owner_gid="$(stat -c '%g' "$repo_root")"
if [[ -n "${SUDO_USER:-}" ]] && id -u "$SUDO_USER" >/dev/null 2>&1; then
    data_owner_uid="$(id -u "$SUDO_USER")"
    data_owner_gid="$(id -g "$SUDO_USER")"
fi
chown -R "$data_owner_uid:$data_owner_gid" "$usb_repo"
chown "$data_owner_uid:$data_owner_gid" "$data_mount"
sync

echo "$(date '+%Y-%m-%d %H:%M') $commit" >> "$iso_path.flashed"
chown "$data_owner_uid:$data_owner_gid" "$iso_path.flashed"

echo "USB flash completed: $usb_device (repository at ${commit:0:7})"
echo "Noted in $iso_path.flashed"
