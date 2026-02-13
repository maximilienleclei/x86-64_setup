#!/bin/bash

# Dynamically resolve GPU sysfs paths
gpu_binds=()
[ -d /sys/dev ] && gpu_binds+=(--ro-bind /sys/dev /sys/dev)
[ -d /sys/class/drm ] && gpu_binds+=(--ro-bind /sys/class/drm /sys/class/drm)
[ -d /sys/bus/pci ] && gpu_binds+=(--ro-bind /sys/bus/pci /sys/bus/pci)
for card in /sys/class/drm/card[0-9]*; do
  [ -e "$card" ] || continue
  dev_path=$(readlink -f "$card/device")
  [ -d "$dev_path" ] && gpu_binds+=(--ro-bind "$dev_path" "$dev_path")
done

# Dynamically resolve Steam library directories
steam_lib_binds=()
for dir in ~/local/storage/*/play/steam; do
  [ -d "$dir" ] && steam_lib_binds+=(--bind "$dir" "$dir")
done

XAUTH=$(xauth info 2>/dev/null | head -1 | awk '{print $3}')

exec bwrap \
  --clearenv \
  --setenv PATH /usr/bin \
  --setenv HOME /home/maximilienleclei \
  --setenv USER maximilienleclei \
  --setenv XDG_RUNTIME_DIR "$XDG_RUNTIME_DIR" \
  --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY" \
  --setenv DISPLAY "$DISPLAY" \
  --setenv XAUTHORITY "$XAUTH" \
  --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=$XDG_RUNTIME_DIR/bus" \
  --setenv LANG en_US.UTF-8 \
  --setenv LC_ALL en_US.UTF-8 \
  --ro-bind /usr/lib /usr/lib \
  --ro-bind /usr/lib32 /usr/lib32 \
  --symlink /usr/lib /lib \
  --symlink /usr/lib /lib64 \
  --symlink /usr/lib32 /lib32 \
  --ro-bind /usr/bin/basename /usr/bin/basename \
  --ro-bind /usr/bin/bash /usr/bin/bash \
  --ro-bind /usr/bin/bwrap /usr/bin/bwrap \
  --ro-bind /usr/bin/cat /usr/bin/cat \
  --ro-bind /usr/bin/chmod /usr/bin/chmod \
  --ro-bind /usr/bin/cmp /usr/bin/cmp \
  --ro-bind /usr/bin/cp /usr/bin/cp \
  --ro-bind /usr/bin/cut /usr/bin/cut \
  --ro-bind /usr/bin/date /usr/bin/date \
  --ro-bind /usr/bin/dirname /usr/bin/dirname \
  --ro-bind /usr/bin/env /usr/bin/env \
  --ro-bind /usr/bin/expr /usr/bin/expr \
  --ro-bind /usr/bin/find /usr/bin/find \
  --ro-bind /usr/bin/gawk /usr/bin/gawk \
  --symlink /usr/bin/gawk /usr/bin/awk \
  --ro-bind /usr/bin/getopt /usr/bin/getopt \
  --ro-bind /usr/bin/grep /usr/bin/grep \
  --ro-bind /usr/bin/head /usr/bin/head \
  --ro-bind /usr/bin/id /usr/bin/id \
  --ro-bind /usr/bin/gzip /usr/bin/gzip \
  --ro-bind /usr/bin/ldconfig /usr/bin/ldconfig \
  --ro-bind /usr/bin/ldd /usr/bin/ldd \
  --ro-bind /usr/bin/ln /usr/bin/ln \
  --ro-bind /usr/bin/lspci /usr/bin/lspci \
  --ro-bind /usr/bin/ls /usr/bin/ls \
  --ro-bind /usr/bin/md5sum /usr/bin/md5sum \
  --ro-bind /usr/bin/mkdir /usr/bin/mkdir \
  --ro-bind /usr/bin/mktemp /usr/bin/mktemp \
  --ro-bind /usr/bin/mv /usr/bin/mv \
  --ro-bind "$(readlink -f /usr/bin/python3)" /usr/bin/python3 \
  --ro-bind /usr/bin/readlink /usr/bin/readlink \
  --ro-bind /usr/bin/realpath /usr/bin/realpath \
  --ro-bind /usr/bin/rm /usr/bin/rm \
  --ro-bind /usr/bin/rmdir /usr/bin/rmdir \
  --ro-bind /usr/bin/sed /usr/bin/sed \
  --ro-bind /usr/bin/sleep /usr/bin/sleep \
  --ro-bind /usr/bin/sort /usr/bin/sort \
  --ro-bind /usr/bin/stat /usr/bin/stat \
  --symlink /usr/bin/bash /usr/bin/sh \
  --ro-bind /usr/bin/tail /usr/bin/tail \
  --ro-bind /usr/bin/tar /usr/bin/tar \
  --ro-bind /usr/bin/tee /usr/bin/tee \
  --ro-bind /usr/bin/touch /usr/bin/touch \
  --ro-bind /usr/bin/tr /usr/bin/tr \
  --ro-bind /usr/bin/true /usr/bin/true \
  --ro-bind /usr/bin/uname /usr/bin/uname \
  --ro-bind /usr/bin/wc /usr/bin/wc \
  --ro-bind /usr/bin/which /usr/bin/which \
  --ro-bind /usr/bin/xauth /usr/bin/xauth \
  --ro-bind /usr/bin/xdg-user-dir /usr/bin/xdg-user-dir \
  --ro-bind /usr/bin/xz /usr/bin/xz \
  --ro-bind /usr/bin/zenity /usr/bin/zenity \
  --symlink /usr/bin /bin \
  --symlink /usr/bin /sbin \
  --ro-bind /usr/share /usr/share \
  --ro-bind /usr/lib/steam /usr/lib/steam \
  --ro-bind /etc/fonts /etc/fonts \
  --ro-bind /etc/locale.conf /etc/locale.conf \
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
  --bind ~/local/app/Steam /home/maximilienleclei \
  "${steam_lib_binds[@]}" \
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
  --tmpfs /sys \
  "${gpu_binds[@]}" \
  --ro-bind /sys/devices /sys/devices \
  --proc /proc \
  --unshare-uts \
  --unshare-cgroup \
  --hostname localhost \
  --cap-drop ALL \
  --die-with-parent \
  -- /usr/lib/steam/bin_steam.sh "$@"
