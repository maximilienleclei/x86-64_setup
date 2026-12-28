# shellcheck shell=bash
# Sourced by build_iso.sh, build_iso_container.sh and flash_iso.sh.

# Where the ISOs and the USB backups go. They are gigabytes each: keep them in
# ~/Downloads (persisted, not synced), never beside the checkout, which Proton
# Drive uploads to every machine. X86_64_SETUP_ISO_OUTPUT_DIR chooses another
# directory. The home is spelled out: the scripts may run under sudo.
iso_output_dir() {
    printf '%s\n' "${X86_64_SETUP_ISO_OUTPUT_DIR:-/home/max/Downloads/x86-64_setup_iso_output}"
}
