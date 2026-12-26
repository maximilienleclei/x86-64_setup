# shellcheck shell=bash
# The game folders of the publishers' launchers (Battle.net, the Ankama Launcher, the Epic Games
# Launcher) on the USB SSD, the only drive their games may be on (the Digital Play Interface's
# play/launchers.py DRIVE). A launcher's script makes each of its games' folders when it starts, so
# the launcher can install any of them by itself, and removes those still empty once it has closed
# (games and all): an empty one exists only while it is open. An empty one is no game to the
# Digital Play Interface (play/scan.py) meanwhile.
#
# Installed as /usr/local/lib/x86-64-setup/launcher_folders.sh and loaded by those launchers with:
#   source /usr/local/lib/x86-64-setup/launcher_folders.sh
# Tests: test/test_launcher_folders.py.

launcher_folders_drive=/home/max/mnt/USB_SSD_900GB

# launcher_folders_make <array name> <game>...
# Each game's folder on the USB SSD, made if missing, appended to the array; nothing when the SSD
# isn't plugged in (its mount point is then a folder of the home: nothing is made in it).
launcher_folders_make() {
    local -n launcher_folders_into="$1"
    shift
    mountpoint -q "$launcher_folders_drive" || return 0
    local game
    for game in "$@"; do
        mkdir -p "$launcher_folders_drive/$game"
        launcher_folders_into+=("$launcher_folders_drive/$game")
    done
}

# launcher_folders_remove_empty <folder>...
# Each folder holding no file, at any depth (nothing installed in it, the launcher's own folder in
# it empty, or what its uninstall left), is removed. A folder with a file keeps every folder.
launcher_folders_remove_empty() {
    local folder
    for folder in "$@"; do
        [ -d "$folder" ] || continue
        if [ -z "$(find "$folder" ! -type d -print -quit 2>/dev/null)" ]; then
            find "$folder" -depth -type d -empty -delete 2>/dev/null || true
        fi
    done
}

# launcher_folders_run <folder>... -- <command>...
# The launcher (its command, in the foreground), then its folders still empty removed; its status.
launcher_folders_run() {
    local folders=()
    while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do
        folders+=("$1")
        shift
    done
    shift
    local status=0
    "$@" || status=$?
    launcher_folders_remove_empty "${folders[@]}"
    return "$status"
}
