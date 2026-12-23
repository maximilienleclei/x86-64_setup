#!/bin/bash
# Epic's launcher and the games it starts (Windows ones through the Proton it downloads
# itself), in one sandbox: its home is ~/app/Epic Games Launcher, its games on
# the USB SSD only, of which it sees their folders alone (game_folders), where it is plugged in.

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

app_name="Epic Games Launcher"
app_home="/home/max/app/Epic Games Launcher"
mkdir -p "$app_home"

sandbox_require_session "$app_name"
sandbox_gpu_binds
sandbox_nvidia_binds
sandbox_audio_binds
sandbox_environment_args
sandbox_etc_binds
sandbox_namespace_args
sandbox_url_opener_binds
# bwrap, python3 and the shell's tools: Proton and the Steam runtime it runs in
sandbox_usr_binds \
  basename bash bwrap cat chmod cmp cp cut date dirname env expr find gawk gdbus getopt grep \
  gzip head id ldconfig ldd ln ls lspci md5sum mkdir mktemp mv python3 readlink realpath rm rmdir \
  sed sleep sort stat tail tar tee touch tr true uname wc which xauth xdg-user-dir xz zstd \
  EpicGamesLauncher
sandbox_share_binds /usr/share/icons /usr/share/glycin-loaders /usr/share/fonts \
  /usr/share/mime /usr/share/glib-2.0 /usr/share/themes /usr/share/X11 /usr/share/xkeyboard-config-2 /usr/share/vulkan \
  /usr/share/zoneinfo /usr/share/ca-certificates /usr/share/p11-kit /usr/share/locale /usr/share/fontconfig

# What Easy Anti-Cheat's requirements are read from (Fortnite only starts where they are met):
# read-only, and of the firmware's variables only these two
eac_binds=()
for path in \
  /sys/class/tpm /sys/firmware/acpi/tables /sys/kernel/iommu_groups /sys/kernel/btf \
  /sys/kernel/security/lockdown /sys/kernel/security/lsm \
  /sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c \
  /sys/firmware/efi/efivars/SetupMode-8be4df61-93ca-11d2-aa0d-00e098032b8c \
; do
  [ -e "$path" ] && eac_binds+=(--ro-bind "$path" "$path")
done

# Its games' folders on the drives, beside the others': the Digital Play Interface's games that come from
# it (its sources.tsv), as games.tsv names them, on the USB SSD. Epic
# installs a game in a folder of its own, named as it names the game, in the one it is given:
# "Fall Guys/FallGuys".
# Where the USB SSD is plugged in, each game's folder is there, made if missing (an empty one is no game to
# the Digital Play Interface: config/app/Digital Play Interface/play/scan.py), so the launcher can install
# any of them; not plugged in, its mount point is a folder of the home: nothing is made in it
ssd=/home/max/mnt/USB_SSD_900GB
plugged_in=0
mountpoint -q "$ssd" && plugged_in=1
sources="/home/max/produce/x86-64_setup/config/app/Digital Play Interface/data/sources.tsv"
game_folders=()
if [ -f "$sources" ]; then
  while IFS=$'\t' read -r game _ source; do
    if [ "$source" = "Epic Games Launcher" ]; then
      folder="$ssd/$game"
      if [ "$plugged_in" = 1 ]; then
        mkdir -p "$folder"
        game_folders+=("$folder")
      fi
    fi
  done < "$sources"
fi
drive_binds=()
for dir in "${game_folders[@]}"; do
  drive_binds+=(--bind "$dir" "$dir")
done
# What it installed there, shared with the other machines through the drive (the USB SSD goes from one
# to another): config/app/lib/launcher_records.py
/usr/local/lib/x86-64-setup/launcher-records epic \
  "$app_home/.local/share/com.epicgames.eglv2/installations.jsonl" "${game_folders[@]}" || true

# Easy Anti-Cheat's service runs outside (package/easyanticheat-eos/), reached by its abstract socket: the game only
# looks whether it and the user's authorization are there. Without them it would install its own.
for path in /usr/local/bin/easyanticheat_eos /var/lib/easyanticheat_eos; do
  [ -e "$path" ] && eac_binds+=(--ro-bind "$path" "$path")
done

# The games run through Xwayland
x11_binds=()
if [ -n "${DISPLAY:-}" ]; then
  xauthority="${XAUTHORITY:-}"
  if [ -n "$xauthority" ] && [ -f "$xauthority" ]; then
    x11_binds+=(--setenv XAUTHORITY "$xauthority" --ro-bind "$xauthority" "$xauthority")
  fi
  x11_binds+=(--setenv DISPLAY "$DISPLAY" --ro-bind /tmp/.X11-unix /tmp/.X11-unix)
fi

# Controllers
input_binds=()
[ -d /dev/input ] && input_binds+=(--dev-bind /dev/input /dev/input --ro-bind-try /run/udev/data /run/udev/data)
[ -e /dev/ntsync ] && input_binds+=(--dev-bind /dev/ntsync /dev/ntsync)

# Its own name: a second start (a com.epicgames.launcher: link) reaches the running one. No
# wallet: an app that may use it can read the other apps' entries as well.
#
# Its tray icon's name holds its process id, and the session shares those names (config/app/Discord/Discord.sh):
# it stops at a name taken, so it runs as process 4 below, which no other sandbox's app does.
sandbox_session_bus "$app_name" \
  "${sandbox_bus_desktop_rules[@]}" \
  --own=org.freedesktop.StatusNotifierItem-4-1 \
  --own=org.kde.StatusNotifierItem-4-1 \
  '--own=com.epicgames.*' \
  '--own=org.com_epicgames_eglv2.*'

# Games: where it would install by default, on this machine's disk: empty and read-only
# EGL_DISABLE_SELF_UPDATE: each build of the system installs the newest version
exec bwrap \
  "${environment_args[@]}" \
  --setenv LANG en_US.UTF-8 \
  --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY" \
  --setenv SDL_GAMECONTROLLER_USE_BUTTON_LABELS 0 \
  --setenv EGL_DISABLE_SELF_UPDATE 1 \
  "${usr_binds[@]}" \
  --ro-bind /usr/lib32 /usr/lib32 \
  --symlink /usr/lib32 /lib32 \
  --symlink /usr/bin /sbin \
  --symlink /usr/bin/gawk /usr/bin/awk \
  "${share_binds[@]}" \
  "${url_opener_binds[@]}" \
  "${etc_binds[@]}" \
  --ro-bind /etc/machine-id /etc/machine-id \
  --ro-bind /etc/ld.so.conf /etc/ld.so.conf \
  --ro-bind /etc/ld.so.conf.d /etc/ld.so.conf.d \
  --bind "$app_home" /home/max \
  --tmpfs /home/max/Games --remount-ro /home/max/Games \
  "${drive_binds[@]}" \
  --tmpfs /tmp \
  --proc /proc \
  --dev /dev \
  --dev-bind /dev/dri /dev/dri \
  "${nvidia_binds[@]}" \
  "${input_binds[@]}" \
  --tmpfs /dev/shm \
  --tmpfs /sys \
  "${gpu_binds[@]}" \
  --ro-bind /sys/devices /sys/devices \
  --ro-bind-try /sys/class/input /sys/class/input \
  --ro-bind-try /sys/class/hidraw /sys/class/hidraw \
  "${eac_binds[@]}" \
  --perms 0700 --dir "$XDG_RUNTIME_DIR" \
  "${x11_binds[@]}" \
  --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" \
  "${audio_binds[@]}" \
  "${session_bus_binds[@]}" \
  "${namespace_args[@]}" \
  -- /usr/bin/bash -c '(exit 0); /usr/bin/EpicGamesLauncher "$@" & wait $!' x86-64-setup-epic "$@"
