#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd -- "$script_dir/../.." && pwd)"

# shellcheck source=build/install/output_dir.sh
source "$script_dir/output_dir.sh"
output_dir="$(iso_output_dir)"
image_name="${X86_64_SETUP_ISO_BUILDER_IMAGE:-x86-64-setup-iso-builder:local}"
host_uid="$(id -u)"
host_gid="$(id -g)"

if command -v docker >/dev/null 2>&1; then
    container_runtime=(docker)
    container_runtime_name=docker
elif command -v podman >/dev/null 2>&1; then
    # mkarchiso mounts filesystems and /dev inside the builder. A rootless
    # --privileged Podman container cannot perform those mounts, so use the
    # rootful Podman store when the script is run by an unprivileged user.
    if [[ "$EUID" -eq 0 ]]; then
        container_runtime=(podman)
    elif command -v sudo >/dev/null 2>&1; then
        container_runtime=(sudo podman)
    else
        echo "Rootful Podman (or Docker) is required to build the ISO" >&2
        exit 1
    fi
    container_runtime_name=podman
else
    echo "Install Docker or Podman to use the containerized ISO builder" >&2
    exit 1
fi

mkdir -p "$output_dir"

if [[ "$container_runtime_name" == docker ]]; then
    "${container_runtime[@]}" build --pull \
        -f "$script_dir/Containerfile" \
        -t "$image_name" \
        "$script_dir"
else
    "${container_runtime[@]}" build --pull=always \
        -f "$script_dir/Containerfile" \
        -t "$image_name" \
        "$script_dir"
fi

"${container_runtime[@]}" run --rm --privileged \
    -e X86_64_SETUP_ISO_OUTPUT_DIR=/work/output \
    -v "$repo_root:/work/x86-64_setup:ro" \
    -v "$output_dir:/work/output" \
    "$image_name"

if [[ "${container_runtime[0]}" == sudo ]]; then
    find "$output_dir" -maxdepth 1 -type f \
        -exec sudo chown -- "$host_uid:$host_gid" {} +
fi
