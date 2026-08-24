#!/usr/bin/env bash

# Read-only disk inventory for identifying the MacBook's stable Linux device ID.
# Run this script from the V: drive so the report is written back beside it.

set -u

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
report_path="$script_dir/macbook_disk_report.txt"

exec > >(tee "$report_path") 2>&1

printf 'MacBook disk inventory\n'
printf '=====================\n'
printf 'Generated: %s\n' "$(date --iso-8601=seconds)"
printf 'Hostname: %s\n' "$(uname -n)"
printf 'Kernel: %s\n\n' "$(uname -r)"

printf 'Hardware identity\n'
printf '%s\n' '-----------------'
for file in product_name product_version board_name board_version; do
    path="/sys/class/dmi/id/$file"
    if [[ -r "$path" ]]; then
        printf '%s: %s\n' "$file" "$(<"$path")"
    fi
done
printf '\n'

printf 'Block devices\n'
printf '%s\n' '--------------'
lsblk -e7 -o NAME,PATH,MODEL,SERIAL,SIZE,TYPE,FSTYPE,MOUNTPOINTS
printf '\n'

printf 'Block-device hierarchy (useful when / is encrypted)\n'
printf '%s\n' '----------------------------------------------------'
lsblk -e7 -s -o NAME,PATH,MODEL,SERIAL,SIZE,TYPE,FSTYPE,MOUNTPOINTS
printf '\n'

printf 'Root filesystem\n'
printf '%s\n' '----------------'
findmnt -no SOURCE,FSTYPE,TARGET / || true
printf '\n'

printf '/dev/disk/by-id mappings\n'
printf '%s\n' '------------------------'
for link in /dev/disk/by-id/*; do
    if [[ -L "$link" ]]; then
        printf '%s -> %s\n' "$link" "$(readlink -f "$link")"
    fi
done

printf '\nReport saved to: %s\n' "$report_path"
