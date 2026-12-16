#!/bin/bash

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

mkdir -p ~/app/Steam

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

sandbox_nvidia_binds

# Hide directories in /usr/lib and /usr/lib32 that Steam doesn't need
# (blanket ro-bind first, then tmpfs overlay to mask them)
hide_binds=()
for dir in \
  /usr/lib/pcsx2 /usr/lib/wine \
  /usr/lib/jellyfin /usr/lib/jellyfin-ffmpeg \
  /usr/lib/librewolf /usr/lib/mozilla \
  /usr/lib/emacs /usr/lib/git-core /usr/lib/node_modules \
  /usr/lib/podman /usr/lib/samba /usr/lib/cups \
  /usr/lib/freerdp /usr/lib/openvpn /usr/lib/criu /usr/lib/compel \
  /usr/lib/clang /usr/lib/gcc /usr/lib/cmake /usr/lib/ldscripts \
  /usr/lib/perl5 /usr/lib/lua /usr/lib/guile /usr/lib/tcl8.6 \
  /usr/lib/dracut /usr/lib/initcpio /usr/lib/firmware /usr/lib/modules \
  /usr/lib/systemd /usr/lib/udev /usr/lib/sddm /usr/lib/polkit-1 \
  /usr/lib/firewalld /usr/lib/NetworkManager /usr/lib/ModemManager \
  /usr/lib/bluetooth /usr/lib/pppd /usr/lib/cryptsetup \
  /usr/lib/ntfs-3g /usr/lib/e2fsprogs /usr/lib/ostree /usr/lib/libostree \
  /usr/lib/gnupg /usr/lib/ssh /usr/lib/sudo /usr/lib/pcsc \
  /usr/lib/xorg /usr/lib/plasma-discover \
; do
  [ -d "$dir" ] && hide_binds+=(--tmpfs "$dir")
done

# Hide directories in /usr/share that Steam doesn't need
for dir in \
  /usr/share/dolphin-emu /usr/share/mgba /usr/share/pcsx2 \
  /usr/share/jellyfin /usr/share/nextcloud /usr/share/wine \
  /usr/share/emacs /usr/share/vim /usr/share/fish /usr/share/zsh \
  /usr/share/git /usr/share/git-core /usr/share/git-gui /usr/share/gitk /usr/share/gitweb \
  /usr/share/chromium /usr/share/google-chrome /usr/share/FreeRDP \
  /usr/share/openvpn /usr/share/containers /usr/share/flatpak /usr/share/ostree \
  /usr/share/aclocal /usr/share/aclocal-1.18 /usr/share/autoconf /usr/share/automake-1.18 \
  /usr/share/bison /usr/share/cmake /usr/share/clang /usr/share/clang-doc \
  /usr/share/gcc-15.2.1 /usr/share/gdb /usr/share/libtool \
  /usr/share/makepkg /usr/share/makepkg-template \
  /usr/share/man /usr/share/info /usr/share/doc /usr/share/gtk-doc \
  /usr/share/pkgconfig /usr/share/vala /usr/share/PySide6 /usr/share/opencv4 \
  /usr/share/scan-build /usr/share/scan-view /usr/share/opt-viewer \
  /usr/share/source-highlight /usr/share/installed-tests \
  /usr/share/systemd /usr/share/sddm /usr/share/polkit-1 \
  /usr/share/ModemManager /usr/share/mobile-broadband-provider-info \
  /usr/share/nftables /usr/share/iptables /usr/share/xtables \
  /usr/share/audit-rules /usr/share/mdadm /usr/share/smartmontools \
  /usr/share/pacman /usr/share/libalpm /usr/share/mkinitcpio \
  /usr/share/gnupg /usr/share/wireguard-tools \
; do
  [ -d "$dir" ] && hide_binds+=(--tmpfs "$dir")
done

# Dynamically resolve Steam library directories from raw device names.
steam_lib_binds=()
storage_root=~/mnt
for dir in "$storage_root"/*/play/steam; do
  [ -d "$dir" ] && steam_lib_binds+=(--bind "$dir" "$dir")
done

# Custom Proton prefixes (used via STEAM_COMPAT_DATA_PATH in launch options)
prefix_dir=~/app/proton_prefixes
[ -d "$prefix_dir" ] && steam_lib_binds+=(--bind "$prefix_dir" "$prefix_dir")

# X11/XAuth binds (optional — only needed for X11 sessions)
x11_binds=()
XAUTH=$(xauth info 2>/dev/null | head -1 | awk '{print $3}')
if [ -n "$DISPLAY" ]; then
  [ -n "$XAUTH" ] && x11_binds+=(--setenv XAUTHORITY "$XAUTH" --ro-bind "$XAUTH" "$XAUTH")
  x11_binds+=(--setenv DISPLAY "$DISPLAY")
  [ -d /tmp/.X11-unix ] && x11_binds+=(--ro-bind /tmp/.X11-unix /tmp/.X11-unix)
fi

# Filtered session bus (config/app/lib/sandbox.sh): the desktop services, the names
# Steam's runtime registers to start games next to the client, and GameMode.
sandbox_session_bus "Steam" \
  "${sandbox_bus_desktop_rules[@]}" \
  '--own=com.steampowered.*' \
  --talk=com.feralinteractive.GameMode

# SDL_GAMECONTROLLER_USE_BUTTON_LABELS=0: the games read every controller by the position of
# its buttons, as the session does (config/home/.config/environment.d/20-controller-layout.conf).
# STEAM_FORCE_CLIENT=scout: Steam's own switch for its previous client. A fresh
# Steam installation (a new machine) starts the newer one (Steam Runtime 3 client
# container), which hangs at startup in this sandbox, with no window at all:
# its steam-runtime-launch-client waits for the launcher service's
# ProcessExited signal, which the service sends to the client's unique bus
# name, and xdg-dbus-proxy denies it (--sloppy-names doesn't help). To drop
# this switch: a proxy rule that lets it through, or a private bus between
# Steam's own processes.
exec bwrap \
  --clearenv \
  --setenv PATH /usr/bin \
  --setenv HOME /home/max \
  --setenv USER max \
  --setenv XDG_RUNTIME_DIR "$XDG_RUNTIME_DIR" \
  --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY" \
  "${x11_binds[@]}" \
  --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=$XDG_RUNTIME_DIR/bus" \
  --setenv LANG en_US.UTF-8 \
  --setenv STEAM_FORCE_CLIENT scout \
  --setenv SDL_GAMECONTROLLER_USE_BUTTON_LABELS 0 \
  --setenv LC_ALL en_US.UTF-8 \
  --ro-bind /usr/lib /usr/lib \
  --ro-bind /usr/lib32 /usr/lib32 \
  "${hide_binds[@]}" \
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
  --bind ~/app/Steam /home/max \
  "${steam_lib_binds[@]}" \
  --tmpfs /tmp \
  --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" \
  "${session_bus_binds[@]}" \
  --ro-bind "$XDG_RUNTIME_DIR/pipewire-0" "$XDG_RUNTIME_DIR/pipewire-0" \
  --ro-bind "$XDG_RUNTIME_DIR/pulse" "$XDG_RUNTIME_DIR/pulse" \
  --ro-bind /run/dbus/system_bus_socket /run/dbus/system_bus_socket \
  --dev /dev \
  --dev-bind /dev/dri /dev/dri \
  "${nvidia_binds[@]}" \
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
