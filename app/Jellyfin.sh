#!/bin/bash
jellyfin_home="/home/max/app/Jellyfin"
mkdir -p "$jellyfin_home"/{.config/jellyfin,.local/share/jellyfin,.cache/jellyfin}
storage_root="/home/max/mnt"

storage_binds=()
for dir in "$storage_root"/*/watch-content; do
  [ -d "$dir" ] && storage_binds+=(--mount "type=bind,src=$dir,dst=$dir,ro")
done

exec podman run --rm --replace \
  --name jellyfin \
  --network=host \
  --entrypoint /jellyfin/jellyfin \
  -v "$jellyfin_home/.config/jellyfin:/config" \
  -v "$jellyfin_home/.local/share/jellyfin:/data" \
  -v "$jellyfin_home/.cache/jellyfin:/cache" \
  "${storage_binds[@]}" \
  docker.io/jellyfin/jellyfin \
  --webdir /jellyfin/jellyfin-web \
  --configdir /config \
  --datadir /data \
  --cachedir /cache \
  --ffmpeg /usr/lib/jellyfin-ffmpeg/ffmpeg \
  "$@"
