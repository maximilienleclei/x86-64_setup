#!/bin/bash

# Resolve all shared library dependencies via ldd
# Include Qt plugins, Mesa GBM backends, and PulseAudio in the resolution
mapfile -t libs < <(
  ldd /opt/brave-bin/brave /opt/brave-bin/*.so \
      /usr/lib/qt6/plugins/platforms/libqwayland*.so \
      /usr/lib/gbm/*.so \
      /usr/lib/libpulse.so.0 \
      /usr/lib/pulseaudio/libpulsecommon-*.so \
      2>/dev/null \
    | grep -oP '=> \K/usr/lib[^ ]+' | sort -u
)

# Libraries loaded via dlopen (not caught by ldd)
for lib in \
  /usr/lib/libwayland-client.so.0 \
  /usr/lib/libwayland-cursor.so.0 \
  /usr/lib/libwayland-egl.so.1 \
  /usr/lib/libpipewire-0.3.so.0 \
  /usr/lib/libvulkan.so.1 \
  /usr/lib/libsoftokn3.so \
  /usr/lib/libfreebl3.so \
  /usr/lib/libfreeblpriv3.so \
  /usr/lib/libsqlite3.so.0 \
  /usr/lib/libEGL_mesa.so.0 \
  /usr/lib/libGLX_mesa.so.0 \
  /usr/lib/libnssckbi.so \
  /usr/lib/libpulse.so.0 \
  /usr/lib/libpulse-mainloop-glib.so.0 \
  /usr/lib/pulseaudio/libpulsecommon-17.0.so \
; do
  [ -f "$lib" ] && libs+=("$lib")
done

# Build --ro-bind args for each library
lib_binds=()
for lib in "${libs[@]}"; do
  lib_binds+=(--ro-bind "$lib" "$lib")
done

exec bwrap \
  --setenv XDG_RUNTIME_DIR "$XDG_RUNTIME_DIR" \
  --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY" \
  --setenv HOME /home/maximilienleclei \
  --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=$XDG_RUNTIME_DIR/bus" \
  "${lib_binds[@]}" \
  --ro-bind /usr/lib/ld-linux-x86-64.so.2 /usr/lib/ld-linux-x86-64.so.2 \
  --ro-bind /usr/lib/dri /usr/lib/dri \
  --ro-bind /usr/lib/gbm /usr/lib/gbm \
  --ro-bind /usr/lib/alsa-lib /usr/lib/alsa-lib \
  --ro-bind /usr/lib/locale /usr/lib/locale \
  --ro-bind /usr/lib/pipewire-0.3 /usr/lib/pipewire-0.3 \
  --ro-bind /usr/lib/spa-0.2 /usr/lib/spa-0.2 \
  --ro-bind /usr/lib/qt6/plugins /usr/lib/qt6/plugins \
  --ro-bind /opt/brave-bin /opt/brave-bin \
  --symlink /usr/lib /lib \
  --symlink /usr/lib /lib64 \
  --ro-bind /usr/bin/bash /usr/bin/bash \
  --ro-bind /usr/bin/env /usr/bin/env \
  --symlink /usr/bin /bin \
  --ro-bind /usr/share/fonts /usr/share/fonts \
  --ro-bind /usr/share/icons /usr/share/icons \
  --ro-bind /usr/share/mime /usr/share/mime \
  --ro-bind /usr/share/alsa /usr/share/alsa \
  --ro-bind /etc/alsa/conf.d /etc/alsa/conf.d \
  --ro-bind /usr/share/glvnd /usr/share/glvnd \
  --ro-bind /usr/share/libdrm /usr/share/libdrm \
  --ro-bind /usr/share/X11/xkb /usr/share/X11/xkb \
  --ro-bind /usr/share/qt6 /usr/share/qt6 \
  --ro-bind /etc/fonts /etc/fonts \
  --ro-bind /etc/locale.conf /etc/locale.conf \
  --ro-bind /etc/localtime /etc/localtime \
  --ro-bind /etc/resolv.conf /etc/resolv.conf \
  --ro-bind /etc/ssl /etc/ssl \
  --ro-bind /etc/ca-certificates /etc/ca-certificates \
  --bind ~/local/app/Brave /home/maximilienleclei \
  --tmpfs /tmp \
  --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" \
  --ro-bind "$XDG_RUNTIME_DIR/pipewire-0" "$XDG_RUNTIME_DIR/pipewire-0" \
  --ro-bind "$XDG_RUNTIME_DIR/pulse" "$XDG_RUNTIME_DIR/pulse" \
  --ro-bind "$XDG_RUNTIME_DIR/bus" "$XDG_RUNTIME_DIR/bus" \
  --ro-bind /run/dbus/system_bus_socket /run/dbus/system_bus_socket \
  --dev /dev \
  --dev-bind /dev/dri /dev/dri \
  --bind /dev/shm /dev/shm \
  --ro-bind /sys/dev/char /sys/dev/char \
  --ro-bind /sys/devices /sys/devices \
  --proc /proc \
  --unshare-pid \
  --die-with-parent \
  -- /opt/brave-bin/brave --no-sandbox --test-type --force-dark-mode --enable-features=WebUIDarkMode "$@"
