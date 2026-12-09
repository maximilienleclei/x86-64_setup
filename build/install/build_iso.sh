#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd -- "$script_dir/../.." && pwd)"
profile_source="$script_dir/profile"

# shellcheck source=build/install/output_dir.sh
source "$script_dir/output_dir.sh"
output_dir="$(iso_output_dir)"
mkdir -p "$output_dir"

require_command() {
    if ! command -v "$1" >/dev/null 2>&1; then
        echo "Required command not found: $1" >&2
        exit 1
    fi
}

for command_name in find mkarchiso sed; do
    require_command "$command_name"
done

if [[ ! -x /usr/bin/install ]]; then
    echo "Required command not found: /usr/bin/install" >&2
    exit 1
fi

if [[ ! -f "$repo_root/build/install/install" ]]; then
    echo "Missing repository launcher: $repo_root/build/install/install" >&2
    exit 1
fi

temp_root="$(mktemp -d "${TMPDIR:-/tmp}/x86-64-setup-iso.XXXXXX")"
trap 'rm -rf -- "$temp_root"' EXIT

staged_profile="$temp_root/profile"
staged_output="$temp_root/base-output"

cp -a "$profile_source" "$staged_profile"

# Keep the executable live command sourced from the repository root. The copy
# in the profile is generated staging content, not a second source of truth.
/usr/bin/install -Dm755 \
    "$repo_root/build/install/install" \
    "$staged_profile/airootfs/usr/local/bin/install"

localrepo="$staged_profile/localrepo"
if ! compgen -G "$localrepo/*.pkg.tar.*" >/dev/null; then
    echo "No local live-ISO packages found in $localrepo" >&2
    exit 1
fi

# Git checkouts on filesystems without symlink support can materialize these
# tracked repository links as text files containing their target names. Recreate
# the links in the temporary profile so pacman reads the compressed databases.
for repository_link in x86-64-setup-live.db x86-64-setup-live.files; do
    repository_archive="$localrepo/${repository_link}.tar.gz"
    if [[ ! -f "$repository_archive" ]]; then
        echo "Missing local repository database archive: $repository_archive" >&2
        exit 1
    fi
    ln -sfn "${repository_link}.tar.gz" "$localrepo/$repository_link"
done

# pacman sees the local repository while mkarchiso is running. The source
# profile uses a placeholder so the repository remains portable inside this
# checked-in tree.
localrepo_path="$(cd "$localrepo" && pwd)"
localrepo_replacement="${localrepo_path//&/\\&}"
sed -i \
    "s|__X86_64_SETUP_LOCALREPO__|$localrepo_replacement|g" \
    "$staged_profile/pacman.conf"

mkdir -p "$staged_output"
mkarchiso -v -w "$temp_root/work" -o "$staged_output" "$staged_profile"

base_iso="$(find "$staged_output" -maxdepth 1 -type f -name '*.iso' -print -quit)"
if [[ -z "$base_iso" ]]; then
    echo "mkarchiso did not produce an ISO" >&2
    exit 1
fi

# To the minute: a second build the same day doesn't replace the first
date_tag="$(date +%y%m%d-%H%M)"
iso_name="archlinux-mt7927-setup-${date_tag}.iso"
final_iso="$output_dir/$iso_name"

# Keep the repository out of the ISO. flash_iso.sh puts the single writable
# checkout on X86_64_SETUP, and the live bootstrap finds it by label.
cp "$base_iso" "$final_iso"

package_list="$(find "$temp_root/work" -path '*/iso/arch/pkglist.x86_64.txt' -type f -print -quit)"
if [[ -n "$package_list" ]]; then
    cp "$package_list" "$output_dir/${iso_name%.iso}.pkgs.txt"
fi

(
    cd "$output_dir"
    sha256sum "$iso_name" > "$iso_name.sha256"
)

# The two newest ISOs stay, with their files: the previous one, flashed with
# the commit its .flashed file notes, gives the previous USB back
find "$output_dir" -maxdepth 1 -type f -name 'archlinux-mt7927-setup-*.iso' -printf '%T@ %p\n' |
    sort -nr | tail -n +3 | sed 's/^[^ ]* //' |
    while IFS= read -r old_iso; do
        rm -f -- "$old_iso" "$old_iso.sha256" "$old_iso.flashed" "${old_iso%.iso}.pkgs.txt"
    done

echo "Built: $final_iso"
echo "Checksum: $final_iso.sha256"
