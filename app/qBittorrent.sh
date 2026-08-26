#!/bin/bash

mkdir -p ~/app/qBittorrent
storage_root=~/mnt

# Ensure play/local dirs exist on every configured raw-device mount.
for drive in "$storage_root"/*/; do
  [ -d "$drive" ] && mkdir -p "${drive}play/local"
done

storage_binds=()
for dir in "$storage_root"/*/play/local; do
  [ -d "$dir" ] && storage_binds+=(--mount "type=bind,src=$dir,dst=$dir")
done
for dir in "$storage_root"/*/watch; do
  [ -d "$dir" ] && storage_binds+=(--mount "type=bind,src=$dir,dst=$dir")
done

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
  -v ~/app/qBittorrent:/config \
  "${storage_binds[@]}" \
  lscr.io/linuxserver/qbittorrent:latest
