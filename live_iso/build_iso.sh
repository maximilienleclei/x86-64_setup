#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd -- "$script_dir/.." && pwd)"
profile_source="$script_dir/profile"

output_dir="${ARCH_SETUP_ISO_OUTPUT_DIR:-$repo_root/../arch_setup_iso_output}"
mkdir -p "$output_dir"

require_command() {
    if ! command -v "$1" >/dev/null 2>&1; then
        echo "Required command not found: $1" >&2
        exit 1
    fi
}

for command_name in mkarchiso xorriso rsync sed find; do
    require_command "$command_name"
done

if [[ ! -x /usr/bin/install ]]; then
    echo "Required command not found: /usr/bin/install" >&2
    exit 1
fi

if [[ ! -f "$repo_root/install" ]]; then
    echo "Missing repository launcher: $repo_root/install" >&2
    exit 1
fi

temp_root="$(mktemp -d "${TMPDIR:-/tmp}/arch-setup-iso.XXXXXX")"
trap 'rm -rf -- "$temp_root"' EXIT

staged_profile="$temp_root/profile"
staged_output="$temp_root/base-output"
payload="$temp_root/payload/arch_setup"

cp -a "$profile_source" "$staged_profile"

# Keep the executable live command sourced from the repository root. The copy
# in the profile is generated staging content, not a second source of truth.
/usr/bin/install -Dm755 \
    "$repo_root/install" \
    "$staged_profile/airootfs/usr/local/bin/install"

localrepo="$staged_profile/localrepo"
if ! compgen -G "$localrepo/*.pkg.tar.*" >/dev/null; then
    echo "No local live-ISO packages found in $localrepo" >&2
    exit 1
fi

# Git checkouts on filesystems without symlink support can materialize these
# tracked repository links as text files containing their target names. Recreate
# the links in the temporary profile so pacman reads the compressed databases.
for repository_link in arch-setup-live.db arch-setup-live.files; do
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
    "s|__ARCH_SETUP_LOCALREPO__|$localrepo_replacement|g" \
    "$staged_profile/pacman.conf"

mkdir -p "$(dirname "$payload")"
rsync -a \
    --exclude='__pycache__/' \
    --exclude='*.pyc' \
    --exclude='codex.log' \
    --exclude='logs/' \
    --exclude='macbook_disk_report.txt' \
    --exclude='live_wifi.conf' \
    --exclude='data/' \
    --exclude='temp/' \
    --exclude='trash/' \
    "$repo_root/" "$payload/"

mkdir -p "$staged_output"
mkarchiso -v -w "$temp_root/work" -o "$staged_output" "$staged_profile"

base_iso="$(find "$staged_output" -maxdepth 1 -type f -name '*.iso' -print -quit)"
if [[ -z "$base_iso" ]]; then
    echo "mkarchiso did not produce an ISO" >&2
    exit 1
fi

date_tag="$(date +%y%m%d)"
iso_name="archlinux-mt7927-setup-${date_tag}.iso"
temporary_iso="$temp_root/$iso_name"
final_iso="$output_dir/$iso_name"

# Keep arch_setup outside the compressed live filesystem so the installer
# source is visible at /run/archiso/bootmnt/arch_setup after boot.
xorriso \
    -indev "$base_iso" \
    -outdev "$temporary_iso" \
    -map "$payload" /arch_setup \
    -boot_image any replay \
    -commit \
    -end

cp "$temporary_iso" "$final_iso"

package_list="$(find "$temp_root/work" -path '*/iso/arch/pkglist.x86_64.txt' -type f -print -quit)"
if [[ -n "$package_list" ]]; then
    cp "$package_list" "$output_dir/${iso_name%.iso}.pkgs.txt"
fi

(
    cd "$output_dir"
    sha256sum "$iso_name" > "$iso_name.sha256"
)

echo "Built: $final_iso"
echo "Checksum: $final_iso.sha256"
