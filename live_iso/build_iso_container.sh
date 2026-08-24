#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd -- "$script_dir/.." && pwd)"

output_dir="${ARCH_SETUP_ISO_OUTPUT_DIR:-$repo_root/../arch_setup_iso_output}"
image_name="${ARCH_SETUP_ISO_BUILDER_IMAGE:-arch-setup-iso-builder:local}"

if command -v docker >/dev/null 2>&1; then
    container_runtime=docker
elif command -v podman >/dev/null 2>&1; then
    container_runtime=podman
else
    echo "Install Docker or Podman to use the containerized ISO builder" >&2
    exit 1
fi

mkdir -p "$output_dir"

if [[ "$container_runtime" == docker ]]; then
    docker build --pull \
        -f "$script_dir/Containerfile" \
        -t "$image_name" \
        "$script_dir"
else
    podman build --pull=always \
        -f "$script_dir/Containerfile" \
        -t "$image_name" \
        "$script_dir"
fi

"$container_runtime" run --rm --privileged \
    -e ARCH_SETUP_ISO_OUTPUT_DIR=/work/output \
    -v "$repo_root:/work/arch_setup:ro" \
    -v "$output_dir:/work/output" \
    "$image_name"
