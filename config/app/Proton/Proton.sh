#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

# Windows games through Proton, without the Steam client: umu-launcher runs
# Proton inside the Steam Linux Runtime (it downloads the runtime itself).
#
#   x86-64-setup-umu          <game folder> <program> [args...]   no network
#   x86-64-setup-umu-online   <game folder> <program> [args...]   with network
#   x86-64-setup-proton-steam <game folder> <proton> waitforexitandrun <exe>
#   x86-64-setup-proton-steam-home <game folder> <proton> waitforexitandrun <exe>   no network
#   x86-64-setup-umu-apps     [<game folder>|drive:<drive>...] -- <program> [args...]  with network
#
# The third, with network, is for a game that plays online through the running
# (sandboxed) Steam client, which never learns of the game otherwise: it runs
# Proton's own launcher, not umu (umu empties STEAM_COMPAT_CLIENT_INSTALL_PATH,
# which Proton needs to bridge the game to Steam), and lets the game reach Steam:
# Steam's files read-only at the path its links name (/home/max/.local/share/
# Steam, as in its own sandbox), its ~/.steam (pid, registry), the real
# /dev/shm (its shared memory) and the host's process list (it checks the
# game's process). The caller sets STEAM_COMPAT_* and SteamAppId as Steam would.
#
# The fourth starts a game the same way, but offline and with the Steam client of another home
# (X86_64_SETUP_STEAM_HOME, laid out as Steam's): its files, read-only, and its ~/.steam, whose
# sdk64/steamclient.so Proton bridges the game's own steam_api to. No Steam runs: the game keeps its
# private shared memory and process list, and Steam's save folder as without Steam.
#
# The game folder is the only part of the real home the game sees, read-write
# (games write settings and saves next to themselves). Everything else of
# Proton lives in /home/max/app/Proton, at its real path, so the paths the
# caller passes (PROTONPATH, WINEPREFIX, ...) mean the same inside:
#   /home/max/app/Proton/version/<build>   Proton builds
#   /home/max/app/Proton/prefix/<game>     one prefix per game
#   /home/max/app/Proton/.local/share/umu  the runtime (umu's own)
# The Digital Play Interface starts games this way (play/config.py). The fourth is
# for a Windows game launcher (config/app/Ankama Launcher/): installed in its prefix,
# it sees the folders of its games, none or several. drive:<a ~/mnt drive>: that drive's top too,
# read-only, all of it but those folders hidden (a launcher that installs a game into a folder named
# after it, in the one it is given: Battle.net), and its free space is the drive's.
steam=0
several=0
steam_home=""
case "$(basename "$0")" in
  x86-64-setup-umu)          network_args=(--unshare-net) ;;
  x86-64-setup-umu-online)   network_args=() ;;
  x86-64-setup-proton-steam) network_args=(); steam=1 ;;
  # As Steam would start it, but offline, bridged to the Steam client of another home than the real Steam's
  # (X86_64_SETUP_STEAM_HOME: laid out as Steam's, its .steam/sdk64/steamclient.so and .local/share/Steam): what
  # that client gives the game is that home's affair
  x86-64-setup-proton-steam-home) network_args=(--unshare-net); steam=1
                                  steam_home="${X86_64_SETUP_STEAM_HOME:?X86_64_SETUP_STEAM_HOME: its Steam home}" ;;
  x86-64-setup-umu-apps)     network_args=(); several=1 ;;
  *)
    echo "Proton.sh must be started through one of its installed names," >&2
    echo "for example /usr/local/bin/x86-64-setup-umu." >&2
    exit 1
    ;;
esac

drives=()
if [ "$several" = 1 ]; then
  folders=()
  while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do
    case "$1" in
      drive:*) drives+=("${1#drive:}") ;;
      *) folders+=("$1") ;;
    esac
    shift
  done
  if [ "$#" -lt 2 ]; then
    echo "Usage: $(basename "$0") [<game folder>...] -- <program> [args...]" >&2
    exit 1
  fi
  shift
elif [ "$#" -lt 2 ]; then
  echo "Usage: $(basename "$0") <game folder> <program> [args...]" >&2
  exit 1
else
  folders=("$1")
  shift
fi
game_binds=()
for folder in "${folders[@]}"; do
  game_dir="$(realpath -e -- "$folder")"
  if [ ! -d "$game_dir" ]; then
    echo "Not a folder: $game_dir" >&2
    exit 1
  fi
  case "$game_dir" in
    / | /home | /home/max | /home/max/app | /home/max/app/*)
      echo "Refusing to expose $game_dir as a game folder." >&2
      exit 1
      ;;
  esac
  game_binds+=(--bind "$game_dir" "$game_dir")
done
# A drive's top: read-only, each entry of it hidden (an empty one in its place) but the game folders,
# which are bound over it afterwards
drive_binds=()
for drive in "${drives[@]}"; do
  root="$(realpath -e -- "$drive")"
  case "$root" in
    /home/max/mnt/*/* | /home/max/mnt/) echo "Not a drive: $root" >&2; exit 1 ;;
    /home/max/mnt/*) ;;
    *) echo "Not a drive: $root" >&2; exit 1 ;;
  esac
  drive_binds+=(--ro-bind "$root" "$root")
  for entry in "$root"/* "$root"/.[!.]* "$root"/..?*; do
    [ -e "$entry" ] || [ -L "$entry" ] || continue
    shown=0
    for game in "${game_binds[@]}"; do
      [ "$game" = "$entry" ] && shown=1
    done
    [ "$shown" = 1 ] && continue
    if [ -L "$entry" ]; then
      continue  # (Its target, if on the drive, is hidden itself)
    elif [ -d "$entry" ]; then
      drive_binds+=(--tmpfs "$entry")
    else
      drive_binds+=(--ro-bind /dev/null "$entry")
    fi
  done
done
game_binds=("${drive_binds[@]}" "${game_binds[@]}")

app_home="/home/max/app/Proton"
mkdir -p "$app_home"

# HOME and the XDG folders all point into app_home: a caller's own XDG_*_HOME
# (outside it, hence invisible here) would make umu download its runtime into
# a folder that vanishes with the sandbox.
# No --unshare-ipc: X11's MIT-SHM shares the game's frames with the X server
# through System V shared memory, which a private IPC namespace hides from it
# (Wine games then die on "X Error ... MIT-SHM X_ShmPutImage").

# Without network, umu must not look for a newer runtime (it would fail).
umu_env=()
if [ "${#network_args[@]}" -gt 0 ]; then
  umu_env+=(--setenv UMU_RUNTIME_UPDATE 0)
fi

# A private /dev/shm and process list, and umu, unless the game talks to Steam.
# Without Steam, the game still gets Steam's per-user save folder (userdata),
# read-write: a game saving through Steam's storage keeps one save, whether it
# plays with Steam or without.
isolation_args=(--tmpfs /dev/shm --unshare-pid)
steam_userdata="/home/max/app/Steam/.local/share/Steam/userdata"
steam_binds=()
[ -d "$steam_userdata" ] && steam_binds=(--bind "$steam_userdata" "$steam_userdata")
runner=(/usr/bin/umu-run)
# Every controller as an Xbox 360 one: Proton passes each on as Steam Input
# would, under the Xbox 360's ids, which every game knows. Under its own ids an
# 8BitDo is unknown to some games' controller libraries (InControl, Overcooked's),
# which then ignore it; a Switch Pro controller Proton renames by itself.
# Through Steam, its own Steam Input does this.
controller_env=(--setenv PROTON_EMULATE_STEAMINPUT 1 --setenv PROTON_SPOOF_STEAMINPUT_VIDPID 1)
# The session's mappings of the controllers SDL doesn't know (SDL_GAMECONTROLLERCONFIG_FILE,
# config/system/controllers) are in /usr, and umu's runtime has its own /usr: the host's is at
# /run/host/usr there. Without them Wine's SDL guesses a HORIPAD S's buttons from their order,
# its left one as A. (Proton's own launcher, below, runs on the host's /usr.)
case "${SDL_GAMECONTROLLERCONFIG_FILE:-}" in
  /usr/*) controller_env+=(--setenv SDL_GAMECONTROLLERCONFIG_FILE "/run/host$SDL_GAMECONTROLLERCONFIG_FILE") ;;
esac
if [ "$steam" = 1 ]; then
  controller_env=()
  mkdir -p "$app_home/.steam"
  if [ -z "$steam_home" ]; then  # The real Steam: its shared memory and its view of the game's process
    steam_home="/home/max/app/Steam"
    isolation_args=(--bind /dev/shm /dev/shm)
    steam_binds=()
  fi
  # (Another home's client keeps the private ones, and Steam's save folder: the same saves either way)
  steam_binds+=(
    --ro-bind "$steam_home/.local/share/Steam" /home/max/.local/share/Steam
    --bind "$steam_home/.steam" "$app_home/.steam"
  )
  runner=()
fi

# A launcher (x86-64-setup-umu-apps) is started again for a link it handles (its sign-in's
# answer: config/app/Ankama Launcher/): that start must reach the one running, through the
# same wineserver. So its starts share /tmp (wineserver's socket), /dev/shm (fsync's shared
# memory) and the process list, kept in the session's runtime directory.
tmp_args=(--tmpfs /tmp)
if [ "$several" = 1 ]; then
  shared="${XDG_RUNTIME_DIR:?}/x86-64-setup-umu-apps"
  mkdir -p "$shared/tmp" "$shared/shm"
  chmod 700 "$shared"
  tmp_args=(--bind "$shared/tmp" /tmp)
  isolation_args=(--bind "$shared/shm" /dev/shm)
fi

# Wine draws through X11 (XWayland under Wayland): both sockets when present.
display_binds=()
if [ -n "${WAYLAND_DISPLAY:-}" ] \
    && [ -n "${XDG_RUNTIME_DIR:-}" ] \
    && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
  display_binds+=(--ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY")
fi
if [ -n "${DISPLAY:-}" ]; then
  [ -d /tmp/.X11-unix ] && display_binds+=(--ro-bind /tmp/.X11-unix /tmp/.X11-unix)
  xauthority="${XAUTHORITY:-/home/max/.Xauthority}"
  [ -f "$xauthority" ] && display_binds+=(--setenv XAUTHORITY "$xauthority" --ro-bind "$xauthority" "$xauthority")
fi

device_binds=()
for device_dir in /dev/dri /dev/snd; do
  [ -d "$device_dir" ] && device_binds+=(--dev-bind "$device_dir" "$device_dir")
done
# The players' controllers (X86_64_SETUP_CONTROLLERS, P1's first: the Digital Play Interface's) as one Steam
# Input pad each, in their order (config/app/Proton/player_pads.py): Wine orders the controllers by their
# ids, a pad by its number. The game sees the pads only, under the Xbox 360's ids; they go with the sandbox (their
# maker ends with this process, which becomes bwrap); X86_64_SETUP_PAD_ORDER=reversed: P1's last, for a game that
# numbers its players the other way round (the Digital Play Interface's play/rewired.py). Not for a launcher's starts, which share one Wine, nor through
# the real Steam, whose Steam Input makes its own; without a pad, the controllers themselves, in that order.
pad_devices=()
if [ "$several" = 0 ] && [ "$steam_home" != /home/max/app/Steam ] && [ -n "${X86_64_SETUP_CONTROLLERS:-}" ] \
    && command -v x86-64-setup-player-pads >/dev/null; then
  IFS=: read -r -a players <<<"$X86_64_SETUP_CONTROLLERS"
  pad_order=()
  [ "${X86_64_SETUP_PAD_ORDER:-}" = reversed ] && pad_order=(--reversed)
  mapfile -t pad_devices < <(x86-64-setup-player-pads "${pad_order[@]}" "$$" "${players[@]}")
fi
if [ "${#pad_devices[@]}" -gt 0 ]; then
  sandbox_pad_binds "${pad_devices[@]}"
  # Wine's own pads (PROTON_EMULATE_STEAMINPUT) would all be number 0; through SDL (PROTON_PREFER_SDL) or under
  # Wayland without Steam, Proton drops Steam Input's
  controller_env=(--unsetenv PROTON_EMULATE_STEAMINPUT --unsetenv PROTON_PREFER_SDL --unsetenv PROTON_USE_SDL
                  --setenv PROTON_NO_STEAMINPUT 0 --setenv PROTON_SPOOF_STEAMINPUT_VIDPID 1)
else
  sandbox_input_binds  # The controllers in the players' order
fi
device_binds+=("${input_binds[@]}")
sandbox_nvidia_binds

# `--ro-bind / /` below would also show the session's whole runtime directory:
# the real D-Bus socket, systemd's private socket, other applications'
# sockets. Cover it and put back only sound and a filtered bus; the display
# socket is added by display_binds.
sandbox_private_runtime_dir "Proton" "${sandbox_bus_desktop_rules[@]}"

exec bwrap \
  --ro-bind / / \
  --tmpfs /home \
  --bind "$app_home" "$app_home" \
  --setenv HOME "$app_home" \
  --setenv XDG_DATA_HOME "$app_home/.local/share" \
  --setenv XDG_CONFIG_HOME "$app_home/.config" \
  --setenv XDG_CACHE_HOME "$app_home/.cache" \
  --setenv XDG_STATE_HOME "$app_home/.local/state" \
  --dev /dev \
  "${device_binds[@]}" \
  "${nvidia_binds[@]}" \
  "${tmp_args[@]}" \
  "${game_binds[@]}" \
  --proc /proc \
  "${network_args[@]}" \
  "${isolation_args[@]}" \
  --unshare-uts \
  --unshare-cgroup \
  --hostname localhost \
  --cap-drop ALL \
  --new-session \
  "${runtime_dir_binds[@]}" \
  "${display_binds[@]}" \
  "${umu_env[@]}" \
  "${controller_env[@]}" \
  "${steam_binds[@]}" \
  --die-with-parent \
  -- "${runner[@]}" "$@"
