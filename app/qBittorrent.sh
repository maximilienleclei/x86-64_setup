#!/bin/bash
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
  -v ~/local/storage:/home/maximilienleclei/local/storage \
  -v ~/cloud/torrent:/home/maximilienleclei/cloud/torrent \
  lscr.io/linuxserver/qbittorrent:latest
