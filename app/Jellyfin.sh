#!/bin/bash
exec bwrap \
  --ro-bind /usr/lib /usr/lib \
  --symlink /usr/lib /lib \
  --symlink /usr/lib /lib64 \
  --ro-bind /usr/bin/bash /usr/bin/bash \
  --ro-bind /usr/bin/env /usr/bin/env \
  --ro-bind /usr/bin/ffmpeg /usr/bin/ffmpeg \
  --ro-bind /usr/bin/ffprobe /usr/bin/ffprobe \
  --symlink /usr/bin /bin \
  --ro-bind /usr/share/dotnet /usr/share/dotnet \
  --ro-bind /usr/share/jellyfin /usr/share/jellyfin \
  --ro-bind /etc/jellyfin /etc/jellyfin \
  --ro-bind /etc/localtime /etc/localtime \
  --ro-bind /etc/resolv.conf /etc/resolv.conf \
  --ro-bind /etc/ssl /etc/ssl \
  --ro-bind /etc/ca-certificates /etc/ca-certificates \
  --ro-bind /etc/fonts /etc/fonts \
  --bind ~/local/app/Jellyfin /home/maximilienleclei \
  --ro-bind ~/local/storage/g/watch /home/maximilienleclei/media \
  --tmpfs /tmp \
  --dev /dev \
  --proc /proc \
  --die-with-parent \
  -- /usr/lib/jellyfin/jellyfin \
  --webdir /usr/share/jellyfin/web \
  --datadir /home/maximilienleclei/.local/share/jellyfin \
  --configdir /home/maximilienleclei/.config/jellyfin \
  --cachedir /home/maximilienleclei/.cache/jellyfin \
  "$@"
