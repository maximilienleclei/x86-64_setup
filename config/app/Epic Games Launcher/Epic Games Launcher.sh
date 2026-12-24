#!/bin/bash
# Epic's launcher and the games it starts (Windows ones through the Proton it downloads
# itself), in one sandbox: its home is ~/app/Epic Games Launcher, its games on
# the USB SSD only, of which it sees their folders alone (game_folders), where it is plugged in.

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh
# Its games' folders on the USB SSD: made at start, those still empty removed once it has closed
# (config/app/lib/launcher_folders.sh in the repository)
# shellcheck source=config/app/lib/launcher_folders.sh
source /usr/local/lib/x86-64-setup/launcher_folders.sh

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
sources="/home/max/produce/x86-64_setup/config/app/Digital Play Interface/data/sources.tsv"
games=()
if [ -f "$sources" ]; then
  while IFS=$'\t' read -r game _ source; do
    [ "$source" = "Epic Games Launcher" ] && games+=("$game")
  done < "$sources"
fi
game_folders=()
launcher_folders_make game_folders "${games[@]}"
# Started again (a link), it hands over to the one running and ends: its folders stay
running=0
pgrep -f '/usr/bin/EpicGamesLauncher' >/dev/null && running=1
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
# The launcher's folders still empty are removed once it has closed (a start for a link: left alone)
launch=(launcher_folders_run "${game_folders[@]}" --)
[ "$running" = 1 ] && launch=(exec)
"${launch[@]}" bwrap \
  "${environment_args[@]}" \
  --setenv LANG en_US.UTF-8 \
  --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY" \
  --setenv SDL_GAMECONTROLLER_USE_BUTTON_LABELS 0 \
  --setenv SDL_GAMECONTROLLERCONFIG_FILE "${SDL_GAMECONTROLLERCONFIG_FILE:-}" \
  --setenv EGL_DISABLE_SELF_UPDATE 1 \
  "${usr_binds[@]}" \
  --ro-bind-try /usr/share/sdl-gamecontrollerdb /usr/share/sdl-gamecontrollerdb \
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
