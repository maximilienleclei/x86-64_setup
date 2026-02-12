#!/bin/bash
XAUTH=$(xauth info 2>/dev/null | head -1 | awk '{print $3}')
STEAM_LIBRARY_BINDS=""
for dir in ~/local/storage/*/play/steam; do
  [ -d "$dir" ] && STEAM_LIBRARY_BINDS="$STEAM_LIBRARY_BINDS --bind $dir $dir"
done
exec bwrap \
  --setenv XDG_RUNTIME_DIR "$XDG_RUNTIME_DIR" \
  --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY" \
  --setenv DISPLAY "$DISPLAY" \
  --setenv XAUTHORITY "$XAUTH" \
  --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=$XDG_RUNTIME_DIR/bus" \
  --setenv HOME /home/maximilienleclei \
  --ro-bind /usr/lib /usr/lib \
  --ro-bind /usr/lib32 /usr/lib32 \
  --symlink /usr/lib /lib \
  --symlink /usr/lib /lib64 \
  --symlink /usr/lib32 /lib32 \
  --ro-bind /usr/bin /usr/bin \
  --symlink /usr/bin /bin \
  --symlink /usr/bin /sbin \
  --ro-bind /usr/share /usr/share \
  --ro-bind /usr/lib/steam /usr/lib/steam \
  --ro-bind /etc/fonts /etc/fonts \
  --ro-bind /etc/locale.conf /etc/locale.conf \
  --ro-bind /etc/locale.gen /etc/locale.gen \
  --ro-bind /usr/lib/locale /usr/lib/locale \
  --ro-bind /etc/localtime /etc/localtime \
  --ro-bind /etc/resolv.conf /etc/resolv.conf \
  --ro-bind /etc/ssl /etc/ssl \
  --ro-bind /etc/ca-certificates /etc/ca-certificates \
  --ro-bind /etc/host.conf /etc/host.conf \
  --ro-bind /etc/hosts /etc/hosts \
  --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf \
  --ro-bind /etc/passwd /etc/passwd \
  --ro-bind /etc/group /etc/group \
  --ro-bind /etc/machine-id /etc/machine-id \
  --ro-bind /etc/ld.so.cache /etc/ld.so.cache \
  --ro-bind /etc/ld.so.conf /etc/ld.so.conf \
  --ro-bind /etc/ld.so.conf.d /etc/ld.so.conf.d \
  --symlink /etc/ld.so.cache /var/cache/ldconfig/ld.so.cache \
  --bind ~/local/app/Steam /home/maximilienleclei \
  ${STEAM_LIBRARY_BINDS} \
  --tmpfs /tmp \
  --ro-bind /tmp/.X11-unix /tmp/.X11-unix \
  --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" \
  --ro-bind "$XAUTH" "$XAUTH" \
  --ro-bind "$XDG_RUNTIME_DIR/bus" "$XDG_RUNTIME_DIR/bus" \
  --ro-bind "$XDG_RUNTIME_DIR/pipewire-0" "$XDG_RUNTIME_DIR/pipewire-0" \
  --ro-bind "$XDG_RUNTIME_DIR/pulse" "$XDG_RUNTIME_DIR/pulse" \
  --ro-bind /run/dbus/system_bus_socket /run/dbus/system_bus_socket \
  --dev /dev \
  --dev-bind /dev/dri /dev/dri \
  --bind /dev/shm /dev/shm \
  --dev-bind /dev/input /dev/input \
  --dev-bind /dev/uinput /dev/uinput \
  --ro-bind /sys/dev/char /sys/dev/char \
  --ro-bind /sys/devices /sys/devices \
  --ro-bind /sys/class/input /sys/class/input \
  --ro-bind /sys/class/hidraw /sys/class/hidraw \
  --proc /proc \
  --die-with-parent \
  -- /usr/lib/steam/bin_steam.sh "$@"
