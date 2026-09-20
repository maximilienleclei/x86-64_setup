#!/bin/bash
jellyfin_home="/home/max/app/Jellyfin"
mkdir -p "$jellyfin_home"/{.config/jellyfin,.local/share/jellyfin,.cache/jellyfin}
media_paths=(
  "/home/max/mnt/SATA_HDD_8000GB/watch#content"
  "/home/max/mnt/SATA_HDD_8000GB/listen#content"
)

storage_binds=()
for media_path in "${media_paths[@]}"; do
  if [ -d "$media_path" ]; then
    storage_binds+=(--mount "type=bind,src=$media_path,dst=$media_path,rw")
  else
    # The user service retries failed starts while the media drive mounts.
    printf 'Jellyfin media directory is unavailable: %s; retrying via systemd\n' "$media_path" >&2
    exit 1
  fi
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
