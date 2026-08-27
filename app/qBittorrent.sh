#!/bin/bash

mkdir -p ~/app/qBittorrent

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
  lscr.io/linuxserver/qbittorrent:latest
