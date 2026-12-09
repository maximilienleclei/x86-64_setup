#!/bin/bash
jellyfin_home="/home/max/app/Jellyfin"
mkdir -p "$jellyfin_home"/{.config/jellyfin,.local/share/jellyfin,.cache/jellyfin}
# Videos, and music (listen#content).
media_paths=(
  "/home/max/mnt/SATA_HDD_8000GB/watch#content"
  "/home/max/mnt/SATA_HDD_8000GB/listen#content"
)

# Read-only: Jellyfin keeps its metadata, art and subtitles in its own folders
# (no library saves them with the media), and nothing reached from the
# internet can delete or change the media.
storage_binds=()
for media_path in "${media_paths[@]}"; do
  if [ -d "$media_path" ]; then
    storage_binds+=(--mount "type=bind,src=$media_path,dst=$media_path,ro")
  else
    # The user service retries failed starts while the media drive mounts.
    printf 'Jellyfin media directory is unavailable: %s; retrying via systemd\n' "$media_path" >&2
    exit 1
  fi
done

# A fresh Jellyfin takes its settings from Proton Drive once, before its first
# start; an existing one does not wait for it.
if [ ! -e "$jellyfin_home/.config/jellyfin/system.xml" ] \
    && ! systemctl --user --quiet is-active x86-64-setup-proton-drive-ready.service; then
  printf 'Jellyfin is new and Proton Drive is not ready; retrying via systemd\n' >&2
  exit 1
fi

# Before Jellyfin starts: its mirror's API key, and on a fresh machine its
# settings from Proton Drive (config/app/Jellyfin/jellyfin_mirror.py). Never blocks it.
/usr/local/bin/x86-64-setup-jellyfin-mirror prepare ||
  printf 'Jellyfin mirror: prepare failed, starting Jellyfin anyway\n' >&2

# Rootless podman: the container's root is the user, who owns every mounted
# folder, so Jellyfin needs no capability, and gains none from a setuid file.
exec podman run --rm --replace \
  --name jellyfin \
  --network=host \
  --cap-drop=ALL \
  --security-opt=no-new-privileges \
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
