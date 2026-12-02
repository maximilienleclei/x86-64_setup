#!/bin/bash
# Proton Drive's client keeps its files in ~/app/Proton Drive (data/, cache/,
# logs/), as the other apps keep theirs in ~/app. What it kept before in
# ~/.local/share, ~/.cache and ~/.local/state's proton-drive-ubuntu moves there
# once, before the client starts: neither a re-sync nor a new sign-in follows
# (the session is in the keyring). Those three are bind mounts of persisted
# folders, so their contents are copied, and left as they were: they go with
# their lines in config/base.toml, once every machine has moved.
set -euo pipefail

home="$HOME/app/Proton Drive"
[ -e "$home/data" ] && exit 0  # Moved already, or a client that started here
[ -e "$HOME/.local/share/proton-drive-ubuntu/ubuntu-sync-state.sqlite" ] || exit 0  # Nothing to move

staging="$home/.moving"
rm -rf "$staging"
mkdir -p "$staging"
for pair in ".local/share/proton-drive-ubuntu:data" ".cache/proton-drive-ubuntu:cache" ".local/state/proton-drive-ubuntu:logs"; do
    old="$HOME/${pair%%:*}"
    new="$staging/${pair##*:}"
    mkdir -p "$new"
    if [ -d "$old" ]; then
        cp -a "$old/." "$new/"
    fi
done
for suffix in "" -wal -shm; do
    if [ -e "$staging/data/ubuntu-sync-state.sqlite$suffix" ]; then
        mv "$staging/data/ubuntu-sync-state.sqlite$suffix" "$staging/data/sync-state.sqlite$suffix"
    fi
done
# data/ last: it says the move is done
rm -rf "$home/cache" "$home/logs"
mv "$staging/cache" "$home/cache"
mv "$staging/logs" "$home/logs"
mv "$staging/data" "$home/data"
rmdir "$staging"
echo "Proton Drive's files moved to $home"
