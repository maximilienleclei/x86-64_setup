#!/bin/bash

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

# Its folder: in ~/produce with the rest of the work, which Proton Drive syncs
# but this one (config/app/Proton Drive/system/proton_drive_ready.py NEXTCLOUD_FOLDER)
nextcloud_folder=~/produce/artificial_sapience_research
mkdir -p ~/app/Nextcloud/.socket "$nextcloud_folder"

# Collect .so files from Qt plugin dirs and QML modules Nextcloud actually uses
mapfile -t plugin_sos < <(
  find /usr/lib/qt6/plugins/platforms/libqwayland.so \
       /usr/lib/qt6/plugins/tls \
       /usr/lib/qt6/plugins/sqldrivers/libqsqlite.so \
       /usr/lib/qt6/plugins/iconengines \
       /usr/lib/qt6/plugins/imageformats \
       /usr/lib/qt6/plugins/platformthemes/KDEPlasmaPlatformTheme6.so \
       /usr/lib/qt6/plugins/wayland-decoration-client \
       /usr/lib/qt6/plugins/wayland-graphics-integration-client \
       /usr/lib/qt6/plugins/wayland-shell-integration \
       /usr/lib/qt6/plugins/styles/breeze6.so \
       /usr/lib/qt6/plugins/networkinformation \
       /usr/lib/qt6/plugins/nextcloudsync_vfs_suffix.so \
       /usr/lib/qt6/plugins/nextcloudsync_vfs_xattr.so \
       /usr/lib/qt6/plugins/kf6/kirigami \
       /usr/lib/qt6/plugins/kf6/kwindowsystem \
       /usr/lib/qt6/qml/org/kde/desktop \
       /usr/lib/qt6/qml/org/kde/kirigami \
       /usr/lib/qt6/qml/org/kde/qqc2desktopstyle \
       /usr/lib/qt6/qml/org/kde/sonnet \
       /usr/lib/qt6/qml/Qt5Compat/GraphicalEffects \
       /usr/lib/qt6/qml/Qt/labs/platform \
       /usr/lib/qt6/qml/QtQuick/Controls \
       /usr/lib/qt6/qml/QtQuick/Dialogs \
       /usr/lib/qt6/qml/QtQuick/Effects \
       /usr/lib/qt6/qml/QtQuick/Layouts \
       /usr/lib/qt6/qml/QtQuick/Templates \
       /usr/lib/qt6/qml/QtQuick/Window \
       -name '*.so' -o -name '*.so.*' 2>/dev/null
)

# Resolve all shared library dependencies via ldd
mapfile -t libs < <(
  ldd /usr/bin/nextcloud \
      /usr/bin/bash \
      /usr/bin/gio \
      /usr/bin/gdbus \
      /usr/lib/libnextcloudsync.so.0 \
      /usr/lib/libnextcloud_csync.so.0 \
      /usr/lib/libEGL_mesa.so.0 \
      /usr/lib/libGLX_mesa.so.0 \
      /usr/lib/libproxy/libpxbackend-1.0.so \
      "${plugin_sos[@]}" \
      2>/dev/null \
    | grep -oP '=> \K/usr/lib[^ ]+' | sort -u
)

# Libraries loaded via dlopen (not caught by ldd)
for lib in \
  /usr/lib/libwayland-egl.so.1 \
  /usr/lib/libsoftokn3.so \
  /usr/lib/libfreebl3.so \
  /usr/lib/libfreeblpriv3.so \
  /usr/lib/libsqlite3.so.0 \
  /usr/lib/libEGL_mesa.so.0 \
  /usr/lib/libGLX_mesa.so.0 \
; do
  [ -f "$lib" ] && libs+=("$lib")
done

# libheif is optional.  Keep the bind conditional because bubblewrap rejects
# a bind source that is missing, while Nextcloud itself does not require it.
libheif_binds=()
if [ -d /usr/lib/libheif ]; then
  libheif_binds+=(--ro-bind /usr/lib/libheif /usr/lib/libheif)
fi

# Build --ro-bind args for each library
lib_binds=()
for lib in "${libs[@]}"; do
  lib_binds+=(--ro-bind "$lib" "$lib")
done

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

# Wayland display args (run headless when no display is available)
wayland_args=()
if [ -n "$WAYLAND_DISPLAY" ]; then
  wayland_args+=(
    --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY"
    --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
  )
else
  wayland_args+=(
    --setenv QT_QPA_PLATFORM offscreen
    --ro-bind /usr/lib/qt6/plugins/platforms/libqoffscreen.so /usr/lib/qt6/plugins/platforms/libqoffscreen.so
  )
fi

# Filtered session bus (config/app/lib/sandbox.sh): the desktop services, the wallet
# that holds the account credentials, and the two names the client registers.
sandbox_session_bus "Nextcloud" \
  "${sandbox_bus_desktop_rules[@]}" \
  "${sandbox_bus_secret_rules[@]}" \
  --own=com.nextcloud.desktopclient.nextcloud \
  --own=com.nextcloudgmbh.Nextcloud

exec bwrap \
  --clearenv \
  --setenv PATH /usr/bin \
  --setenv QT_QPA_PLATFORMTHEME kde \
  --setenv XDG_RUNTIME_DIR "$XDG_RUNTIME_DIR" \
  "${wayland_args[@]}" \
  --setenv HOME /home/max \
  --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=$XDG_RUNTIME_DIR/bus" \
  --setenv LC_ALL en_US.UTF-8 \
  "${lib_binds[@]}" \
  --ro-bind /usr/lib/ld-linux-x86-64.so.2 /usr/lib/ld-linux-x86-64.so.2 \
  --ro-bind /usr/lib/dri /usr/lib/dri \
  --ro-bind /usr/lib/gbm /usr/lib/gbm \
  --ro-bind /usr/lib/locale /usr/lib/locale \
  --ro-bind /usr/lib/libproxy /usr/lib/libproxy \
  "${libheif_binds[@]}" \
  --ro-bind /usr/bin/nextcloud /usr/bin/nextcloud \
  --ro-bind /usr/lib/qt6/plugins/platforms/libqwayland.so /usr/lib/qt6/plugins/platforms/libqwayland.so \
  --ro-bind /usr/lib/qt6/plugins/tls /usr/lib/qt6/plugins/tls \
  --ro-bind /usr/lib/qt6/plugins/sqldrivers/libqsqlite.so /usr/lib/qt6/plugins/sqldrivers/libqsqlite.so \
  --ro-bind /usr/lib/qt6/plugins/iconengines /usr/lib/qt6/plugins/iconengines \
  --ro-bind /usr/lib/qt6/plugins/imageformats /usr/lib/qt6/plugins/imageformats \
  --ro-bind /usr/lib/qt6/plugins/platformthemes/KDEPlasmaPlatformTheme6.so /usr/lib/qt6/plugins/platformthemes/KDEPlasmaPlatformTheme6.so \
  --ro-bind /usr/lib/qt6/plugins/wayland-decoration-client /usr/lib/qt6/plugins/wayland-decoration-client \
  --ro-bind /usr/lib/qt6/plugins/wayland-graphics-integration-client /usr/lib/qt6/plugins/wayland-graphics-integration-client \
  --ro-bind /usr/lib/qt6/plugins/wayland-shell-integration /usr/lib/qt6/plugins/wayland-shell-integration \
  --ro-bind /usr/lib/qt6/plugins/styles/breeze6.so /usr/lib/qt6/plugins/styles/breeze6.so \
  --ro-bind /usr/lib/qt6/plugins/networkinformation /usr/lib/qt6/plugins/networkinformation \
  --ro-bind /usr/lib/qt6/plugins/nextcloudsync_vfs_suffix.so /usr/lib/qt6/plugins/nextcloudsync_vfs_suffix.so \
  --ro-bind /usr/lib/qt6/plugins/nextcloudsync_vfs_xattr.so /usr/lib/qt6/plugins/nextcloudsync_vfs_xattr.so \
  --ro-bind /usr/lib/qt6/plugins/kf6 /usr/lib/qt6/plugins/kf6 \
  --ro-bind /usr/lib/qt6/QtWebEngineProcess /usr/lib/qt6/QtWebEngineProcess \
  --ro-bind /usr/lib/qt6/qml /usr/lib/qt6/qml \
  --symlink /usr/lib /lib \
  --symlink /usr/lib /lib64 \
  --ro-bind /usr/bin/bash /usr/bin/bash \
  --ro-bind /usr/bin/sh /usr/bin/sh \
  --ro-bind /usr/bin/env /usr/bin/env \
  --ro-bind /usr/local/bin/nextcloud-open-url /usr/bin/xdg-open \
  --ro-bind /usr/bin/gdbus /usr/bin/gdbus \
  --symlink /usr/bin /bin \
  --ro-bind /usr/share/fonts /usr/share/fonts \
  --ro-bind /usr/share/icons /usr/share/icons \
  --ro-bind /usr/share/mime /usr/share/mime \
  --ro-bind /usr/share/libdrm /usr/share/libdrm \
  --ro-bind /usr/share/glvnd /usr/share/glvnd \
  --ro-bind /usr/share/X11/xkb /usr/share/X11/xkb \
  --ro-bind /usr/share/qt6 /usr/share/qt6 \
  --ro-bind /usr/share/color-schemes /usr/share/color-schemes \
  --ro-bind /usr/share/nextcloud /usr/share/nextcloud \
  --ro-bind /etc/fonts /etc/fonts \
  --ro-bind /etc/locale.conf /etc/locale.conf \
  --ro-bind /etc/localtime /etc/localtime \
  --ro-bind /etc/resolv.conf /etc/resolv.conf \
  --ro-bind /etc/ssl /etc/ssl \
  --ro-bind /etc/ca-certificates /etc/ca-certificates \
  --bind ~/app/Nextcloud /home/max \
  --bind "$nextcloud_folder" "$nextcloud_folder" \
  --bind ~/app/Nextcloud/.socket "$XDG_RUNTIME_DIR/Nextcloud" \
  --tmpfs /tmp \
  "${session_bus_binds[@]}" \
  --ro-bind /run/dbus/system_bus_socket /run/dbus/system_bus_socket \
  --dev /dev \
  --dev-bind /dev/dri /dev/dri \
  --tmpfs /dev/shm \
  --tmpfs /sys \
  "${gpu_binds[@]}" \
  --proc /proc \
  --unshare-pid \
  --unshare-ipc \
  --unshare-uts \
  --unshare-cgroup \
  --hostname localhost \
  --cap-drop ALL \
  --new-session \
  --die-with-parent \
  -- /usr/bin/nextcloud "$@"
