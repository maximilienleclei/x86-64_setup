#!/bin/bash

# Ensure play/local dirs exist on every mounted storage drive
for drive in ~/local/storage/*/; do
  [ -d "$drive" ] && mkdir -p "${drive}play/local"
done

# Dynamically resolve storage directories qBittorrent needs
storage_binds=()
for dir in ~/local/storage/*/play/local; do
  [ -d "$dir" ] && storage_binds+=(-v "$dir:$dir")
done
[ -d ~/local/storage/g/watch ] && storage_binds+=(-v "$HOME/local/storage/g/watch:$HOME/local/storage/g/watch")

exec podman run --rm --replace \
  --name qbittorrent \
  --userns=keep-id \
  --network=host \
  -e PUID=$(id -u) \
  -e PGID=$(id -g) \
  -e TZ=America/Toronto \
  -e WEBUI_PORT=8080 \
  -e XDG_CONFIG_HOME=/config/.config \
  -e XDG_DATA_HOME=/config/.local/share \
  -v ~/local/app/qBittorrent:/config \
  "${storage_binds[@]}" \
  -v ~/cloud/torrent:/home/maximilienleclei/cloud/torrent \
  lscr.io/linuxserver/qbittorrent:latest
