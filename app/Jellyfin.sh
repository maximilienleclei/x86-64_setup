#!/bin/bash
mkdir -p ~/app/Jellyfin/{.config/jellyfin,.local/share/jellyfin,.cache/jellyfin}
storage_root=~/mnt

storage_binds=()
for dir in "$storage_root"/*/watch; do
  [ -d "$dir" ] && storage_binds+=(--mount "type=bind,src=$dir,dst=$dir,ro")
done

exec podman run --rm --replace \
  --name jellyfin \
  --network=host \
  --entrypoint /jellyfin/jellyfin \
  -v ~/app/Jellyfin/.config/jellyfin:/config \
  -v ~/app/Jellyfin/.local/share/jellyfin:/data \
  -v ~/app/Jellyfin/.cache/jellyfin:/cache \
  "${storage_binds[@]}" \
  docker.io/jellyfin/jellyfin \
  --webdir /jellyfin/jellyfin-web \
  --configdir /config \
  --datadir /data \
  --cachedir /cache \
  --ffmpeg /usr/lib/jellyfin-ffmpeg/ffmpeg \
  "$@"
