#!/bin/bash
mkdir -p ~/local/app/Jellyfin/{.config/jellyfin,.local/share/jellyfin,.cache/jellyfin}
exec podman run --rm --replace \
  --name jellyfin \
  --network=host \
  --entrypoint /jellyfin/jellyfin \
  -v ~/local/app/Jellyfin/.config/jellyfin:/config \
  -v ~/local/app/Jellyfin/.local/share/jellyfin:/data \
  -v ~/local/app/Jellyfin/.cache/jellyfin:/cache \
  -v ~/local/storage/g/watch:/home/maximilienleclei/local/storage/g/watch:ro \
  docker.io/jellyfin/jellyfin \
  --webdir /jellyfin/jellyfin-web \
  --configdir /config \
  --datadir /data \
  --cachedir /cache \
  --ffmpeg /usr/lib/jellyfin-ffmpeg/ffmpeg \
  "$@"
