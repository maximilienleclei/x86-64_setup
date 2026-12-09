# shellcheck shell=bash
# Sourced by build_iso.sh, build_iso_container.sh and flash_iso.sh.

# Where the ISOs and the USB backups go. They are gigabytes each: keep them on
# this machine's storage subvolume (~/mnt/<main disk name>, the @storage
# mount), never beside the checkout, which Proton Drive uploads to every
# machine. X86_64_SETUP_ISO_OUTPUT_DIR chooses another directory.
iso_output_dir() {
    if [[ -n "${X86_64_SETUP_ISO_OUTPUT_DIR:-}" ]]; then
        printf '%s\n' "$X86_64_SETUP_ISO_OUTPUT_DIR"
        return 0
    fi
    local storage
    storage="$(findmnt -rn -o TARGET -O subvol=/@storage 2>/dev/null | grep '^/home/' | head -n 1 || true)"
    if [[ -z "$storage" ]]; then
        echo "No storage subvolume (@storage) is mounted: set X86_64_SETUP_ISO_OUTPUT_DIR" >&2
        return 1
    fi
    printf '%s\n' "$storage/x86-64_setup_iso_output"
}
