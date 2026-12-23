#!/bin/bash

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

mkdir -p "$HOME/app/Proton VPN"

# A kill switch left behind blocks every connection. Turned off from Plasma's network
# applet once the app has quit, it keeps its interface (pvpnksintrf1) with no connection
# on it; the next start's kill switch never comes up there, and each connection attempt
# times out (2026-12-18). So, with the app not running and none of its connections
# active, its leftovers protect nothing: remove them and let it make new ones. An active
# one is the permanent kill switch at work, from login until the VPN connects: kept.
clear_stale_kill_switch() {
  pgrep -x -u "$(id -u)" protonvpn-app >/dev/null && return
  nmcli -t -f NAME connection show --active | grep -q '^pvpn-' && return
  local uuid name device
  while IFS=: read -r uuid name; do
    [[ $name == pvpn-* ]] && nmcli connection delete "$uuid" >/dev/null
  done < <(nmcli -t -f UUID,NAME connection show)
  for device in /sys/class/net/pvpnksintrf*; do
    [ -e "$device" ] && nmcli device delete "${device##*/}" >/dev/null
  done
  return 0
}
clear_stale_kill_switch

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

# Hide directories in /usr/lib that ProtonVPN doesn't need
hide_binds=()
for dir in \
  /usr/lib/pcsx2 /usr/lib/wine /usr/lib/steam \
  /usr/lib/jellyfin /usr/lib/jellyfin-ffmpeg \
  /usr/lib/librewolf /usr/lib/mozilla \
  /usr/lib/emacs /usr/lib/git-core /usr/lib/node_modules \
  /usr/lib/podman /usr/lib/samba /usr/lib/cups \
  /usr/lib/freerdp /usr/lib/openvpn /usr/lib/criu /usr/lib/compel \
  /usr/lib/clang /usr/lib/gcc /usr/lib/cmake /usr/lib/ldscripts \
  /usr/lib/perl5 /usr/lib/lua /usr/lib/guile /usr/lib/tcl8.6 \
  /usr/lib/dracut /usr/lib/initcpio /usr/lib/firmware /usr/lib/modules \
  /usr/lib/systemd /usr/lib/udev /usr/lib/sddm /usr/lib/polkit-1 \
  /usr/lib/firewalld /usr/lib/ModemManager \
  /usr/lib/bluetooth /usr/lib/pppd /usr/lib/cryptsetup \
  /usr/lib/ntfs-3g /usr/lib/e2fsprogs /usr/lib/ostree /usr/lib/libostree \
  /usr/lib/ssh /usr/lib/sudo /usr/lib/pcsc \
  /usr/lib/xorg /usr/lib/plasma-discover \
; do
  [ -d "$dir" ] && hide_binds+=(--tmpfs "$dir")
done

# Build GI typelib binds (only what ProtonVPN actually needs)
typelib_binds=()
for typelib in \
  Gtk-4.0 Gdk-4.0 Gsk-4.0 GdkWayland-4.0 GdkX11-4.0 GdkPixbuf-2.0 \
  Graphene-1.0 Adw-1 \
  GLib-2.0 GLibUnix-2.0 GModule-2.0 GObject-2.0 Gio-2.0 GioUnix-2.0 \
  Pango-1.0 PangoCairo-1.0 cairo-1.0 \
  HarfBuzz-0.0 freetype2-2.0 xlib-2.0 \
  NM-1.0 Notify-0.7 Secret-1 \
; do
  [ -f "/usr/lib/girepository-1.0/$typelib.typelib" ] && \
    typelib_binds+=(--ro-bind "/usr/lib/girepository-1.0/$typelib.typelib" "/usr/lib/girepository-1.0/$typelib.typelib")
done

# python-fido2 2.3.0-2 and later link their public_suffix_list.dat to this package's: without
# it the app crashes at startup, and the permanent kill switch leaves no network (2026-12-22).
public_suffix_binds=(--ro-bind-try /usr/share/publicsuffix /usr/share/publicsuffix)

# Filtered session bus (config/app/lib/sandbox.sh): the desktop services, the wallet
# that holds the Proton session, the application's own name (a GTK
# application cannot start without it) and the name of its tray icon.
sandbox_session_bus "Proton VPN" \
  "${sandbox_bus_desktop_rules[@]}" \
  "${sandbox_bus_secret_rules[@]}" \
  --own=proton.vpn.app.gtk \
  --own=org.kde.StatusNotifierItem-proton.vpn.app.gtk-2

exec bwrap \
  --clearenv \
  --setenv PATH /usr/bin \
  --setenv XDG_RUNTIME_DIR "$XDG_RUNTIME_DIR" \
  --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY" \
  --setenv HOME /home/max \
  --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=$XDG_RUNTIME_DIR/bus" \
  --setenv LC_ALL en_US.UTF-8 \
  --ro-bind /usr/lib /usr/lib \
  "${hide_binds[@]}" \
  "${typelib_binds[@]}" \
  --ro-bind "$(readlink -f /usr/bin/python3)" "$(readlink -f /usr/bin/python3)" \
  --symlink "$(basename "$(readlink -f /usr/bin/python3)")" /usr/bin/python3 \
  --symlink python3 /usr/bin/python \
  --ro-bind /usr/bin/protonvpn-app /usr/bin/protonvpn-app \
  --ro-bind /usr/bin/bash /usr/bin/bash \
  --ro-bind /usr/bin/env /usr/bin/env \
  --ro-bind /usr/bin/bwrap /usr/bin/bwrap \
  --ro-bind /usr/bin/ip /usr/bin/ip \
  --ro-bind /usr/bin/gpg /usr/bin/gpg \
  --ro-bind /usr/bin/gpgconf /usr/bin/gpgconf \
  --ro-bind /usr/bin/gpg-agent /usr/bin/gpg-agent \
  --symlink /usr/lib /lib \
  --symlink /usr/lib /lib64 \
  --symlink /usr/bin /bin \
  --symlink /usr/bin /usr/sbin \
  --symlink /usr/bin /sbin \
  --ro-bind /usr/share/fonts /usr/share/fonts \
  --ro-bind /usr/share/icons /usr/share/icons \
  --ro-bind /usr/share/mime /usr/share/mime \
  --ro-bind /usr/share/libdrm /usr/share/libdrm \
  --ro-bind /usr/share/glvnd /usr/share/glvnd \
  --ro-bind /usr/share/X11/xkb /usr/share/X11/xkb \
  --ro-bind /usr/share/glib-2.0 /usr/share/glib-2.0 \
  --ro-bind /usr/share/gtk-4.0 /usr/share/gtk-4.0 \
  --ro-bind /usr/share/glycin-loaders /usr/share/glycin-loaders \
  "${public_suffix_binds[@]}" \
  --ro-bind /etc/ld.so.cache /etc/ld.so.cache \
  --ro-bind /etc/fonts /etc/fonts \
  --ro-bind /etc/locale.conf /etc/locale.conf \
  --ro-bind /etc/localtime /etc/localtime \
  --ro-bind /etc/resolv.conf /etc/resolv.conf \
  --ro-bind /etc/ssl /etc/ssl \
  --ro-bind /etc/ca-certificates /etc/ca-certificates \
  --ro-bind /etc/passwd /etc/passwd \
  --ro-bind /etc/group /etc/group \
  --bind "$HOME/app/Proton VPN" /home/max \
  --tmpfs /tmp \
  --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" \
  "${session_bus_binds[@]}" \
  --symlink /run /var/run \
  --ro-bind /run/dbus/system_bus_socket /run/dbus/system_bus_socket \
  --ro-bind /run/systemd /run/systemd \
  --bind /run/NetworkManager /run/NetworkManager \
  --dev /dev \
  --dev-bind /dev/dri /dev/dri \
  --bind /dev/shm /dev/shm \
  --dev-bind /dev/net/tun /dev/net/tun \
  --tmpfs /sys \
  "${gpu_binds[@]}" \
  --ro-bind /sys/class/net /sys/class/net \
  --proc /proc \
  --unshare-pid \
  --unshare-ipc \
  --unshare-uts \
  --unshare-cgroup \
  --hostname localhost \
  --cap-drop ALL \
  --die-with-parent \
  -- /usr/bin/protonvpn-app "$@"
