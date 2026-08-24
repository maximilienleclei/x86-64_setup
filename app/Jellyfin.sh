#!/bin/bash
mkdir -p ~/local/app/Jellyfin/{.config/jellyfin,.local/share/jellyfin,.cache/jellyfin}

storage_binds=()
for dir in ~/local/storage/*/watch; do
  [ -d "$dir" ] && storage_binds+=(--mount "type=bind,src=$dir,dst=$dir,ro")
done

exec podman run --rm --replace \
  --name jellyfin \
  --network=host \
  --entrypoint /jellyfin/jellyfin \
  -v ~/local/app/Jellyfin/.config/jellyfin:/config \
  -v ~/local/app/Jellyfin/.local/share/jellyfin:/data \
  -v ~/local/app/Jellyfin/.cache/jellyfin:/cache \
  "${storage_binds[@]}" \
  docker.io/jellyfin/jellyfin \
  --webdir /jellyfin/jellyfin-web \
  --configdir /config \
  --datadir /data \
  --cachedir /cache \
  --ffmpeg /usr/lib/jellyfin-ffmpeg/ffmpeg \
  "$@"
