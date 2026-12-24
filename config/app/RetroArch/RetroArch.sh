#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

app_home="/home/max/app/RetroArch"
retroarch_data="/home/max/consume/play/digital/app/RetroArch"
content_paths=(
  "/home/max/consume/play/digital/content"
  "/home/max/mnt/SATA_HDD_8000GB/play#digital#content"
)
retroarch_launch_config="$retroarch_data/retroarch-launch.cfg"
mkdir -p "$app_home"
sandbox_require_proton_drive "RetroArch"

# Saves, the per-platform settings (config: shader presets, core options, overrides, remaps), the
# shaders and the system folder (the BIOS files, the PS2 memory cards, the Wii U, PS3, Xbox and Xbox
# 360 cores' files) are shared through Proton Drive, with the Android devices too; RetroArch's own
# settings (retroarch.cfg) stay in the local app home.
data_binds=()
for shared_dir in saves config shaders system; do
  if [ ! -d "$retroarch_data/$shared_dir" ]; then
    echo "RetroArch shared data is unavailable: $retroarch_data/$shared_dir" >&2
    exit 1
  fi
  data_binds+=(--bind "$retroarch_data/$shared_dir" "$retroarch_data/$shared_dir")
done
# The PS2 BIOS, the same for every machine and Android device: only read
ps2_bios="$retroarch_data/system/pcsx2/bios"
mkdir -p "$ps2_bios"
data_binds+=(--ro-bind "$ps2_bios" "$ps2_bios")
# The PPSSPP core's fonts and firmware files: this PC's (ppsspp-assets), over the shared folder's
# system/PPSSPP, which each device keeps to itself (config/app/Syncthing/RetroArch.stignore)
mkdir -p "$retroarch_data/system/PPSSPP"
data_binds+=(--ro-bind /usr/share/ppsspp/assets "$retroarch_data/system/PPSSPP")
# This PC's own shader presets and content folder options, over the shared folder's of the same
# name: the best presets it holds full speed with, the DS and 3DS screens laid out for its own
# screen (config/host/<host>/retroarch/ in the repository)
host_presets="/usr/local/share/x86-64-setup/retroarch/host-presets"
if [ -d "$host_presets" ]; then
  while IFS= read -r -d '' preset; do
    shared_preset="$retroarch_data/config/${preset#"$host_presets"/}"
    if [ -f "$shared_preset" ]; then
      data_binds+=(--ro-bind "$preset" "$shared_preset")
    fi
  done < <(find "$host_presets" -type f \( -name '*.slangp' -o -name '*.opt' \) -print0)
fi

# ROM folders are exposed read-only.
content_binds=()
for content_path in "${content_paths[@]}"; do
  if [ -d "$content_path" ]; then
    content_binds+=(--ro-bind "$content_path" "$content_path")
  fi
done

# The core launched, and its name, which names its folders in the shared config (its override, its
# remaps): its core info file's (the Wii U core has none)
core=""
for argument in "$@"; do
  [[ "$argument" == */*_libretro.so ]] && core="$argument"
done
# The core's name, which names its remaps' folder: its core info file's (the Wii U core has none)
core_name=""
if [[ "$core" == */cemu_libretro.so ]]; then
  core_name="Cemu"
elif [ -n "$core" ]; then
  core_info="/usr/share/libretro/info/$(basename "$core" .so).info"
  [ -f "$core_info" ] && core_name=$(sed -n 's/^corename = "\(.*\)"$/\1/p' "$core_info")
fi

# The screen's HDR and VRR for this game: screen-profile (config/home/.local/bin/) sets the screens
# for it at once, then says what RetroArch is to use on the main one: HDR where it is in HDR (a game
# from the Digital Play Interface on the TV, the desktop's AOC, legion's panel on mains power), Sync
# to Exact Content Framerate where it has VRR. HDR only for a core with a shader (CRT, handheld):
# HDR's brightness makes up for the mask's dark; a core whose override turns the shader off (the HD
# era's) draws as made, in SDR (--sdr). Written every launch, all of them: RetroArch keeps what it was
# given in its retroarch.cfg. Anything wrong: no HDR, no VRR.
profile_args=(--retroarch)
if [ -n "$core_name" ] \
    && grep -q '^video_shader_enable = "false"' "$retroarch_data/config/$core_name/$core_name.cfg" 2>/dev/null; then
  profile_args+=(--sdr)
fi
display_settings="$app_home/.config/retroarch/x86-64-setup-display.cfg"
mkdir -p "${display_settings%/*}"
if ! /usr/bin/python /home/max/.local/bin/screen-profile "${profile_args[@]}" > "$display_settings"; then
  printf '%s\n' 'video_hdr_enable = "false"' 'vrr_runloop_enable = "false"' \
    'video_fullscreen_x = "0"' 'video_fullscreen_y = "0"' > "$display_settings"
fi
hdr=0
grep -q '^video_hdr_enable = "true"' "$display_settings" && hdr=1

# As many players as controllers on at launch (at least one: a keyboard plays too), on every core:
# each port past them has no controller, so a game counts only those there are (a port given a
# controller is one it counts as connected, whether one is behind it or not). A port with one keeps
# its core's own type, but the Wii U core's, which start empty: a Wii U Pro Controller there (513:
# RETRO_DEVICE_SUBCLASS(RETRO_DEVICE_JOYPAD, 1)), port 1 being the GamePad.
# RetroArch reads a port's type from the remap files alone (not from retroarch.cfg nor an appended
# file): the shared folder's (config/remaps), copied here at every launch, the launched core's with
# the ports added, and RetroArch pointed at the copy. The shared folder isn't written: Proton Drive
# syncs it, and every machine has its own controllers.
ports_settings="$app_home/.config/retroarch/x86-64-setup-ports.cfg"
remaps="$app_home/.config/retroarch/x86-64-setup-remaps"
controllers=$(grep -c -E '^H: Handlers=.*\<js[0-9]+' /proc/bus/input/devices || true)
rm -rf "$remaps"
mkdir -p "$remaps"
[ -d "$retroarch_data/config/remaps" ] && cp -R "$retroarch_data/config/remaps/." "$remaps/"
if [ -n "$core_name" ]; then
  ports=""
  set_ports=()
  for port in 2 3 4 5 6 7 8; do
    if [ "$controllers" -lt "$port" ]; then
      ports+="input_libretro_device_p$port = \"0\""$'\n'
      set_ports+=("$port")
    elif [ "$core_name" = "Cemu" ]; then
      ports+="input_libretro_device_p$port = \"513\""$'\n'
      set_ports+=("$port")
    fi
  done
  mkdir -p "$remaps/$core_name"
  [ -f "$remaps/$core_name/$core_name.rmp" ] || : > "$remaps/$core_name/$core_name.rmp"
  # Every remap of the core: its own, a content folder's, a game's (the one that applies replaces the
  # others). The type RetroArch saved there for a port set here goes first: one line a port.
  for remap in "$remaps/$core_name"/*.rmp; do
    for port in "${set_ports[@]}"; do
      sed -i "/^input_libretro_device_p$port = /d" "$remap"
    done
    printf '%s' "$ports" >> "$remap"
  done
fi
printf 'input_remapping_directory = "/home/max/%s"\n' "${remaps#"$app_home"/}" > "$ports_settings"

display_binds=()
wayland_socket=""
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -n "${XDG_RUNTIME_DIR:-}" ] \
    && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
  wayland_socket="$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
fi
# HDR only on Wayland (XWayland offers Vulkan no HDR color space). RetroArch 1.22 there multiplies
# the screen's pixel size by KDE's scale (11520x6480 on a 3840x2160 screen at 3): screen-profile gives
# it the logical size for its fullscreen, which comes out right. Without HDR, XWayland when it is
# available, with the screen's own size.
if [ "$hdr" = 1 ] && [ -n "$wayland_socket" ]; then
  display_binds+=(--ro-bind "$wayland_socket" "$wayland_socket" --unsetenv DISPLAY)
elif [ -n "${DISPLAY:-}" ] && [ -d /tmp/.X11-unix ]; then
  display_binds+=(--ro-bind /tmp/.X11-unix /tmp/.X11-unix)
  xauthority="${XAUTHORITY:-/home/max/.Xauthority}"
  if [ -f "$xauthority" ]; then
    display_binds+=(--setenv XAUTHORITY "$xauthority" --ro-bind "$xauthority" "$xauthority")
  fi
  display_binds+=(--setenv WAYLAND_DISPLAY "__retroarch_x11_only__")
  display_binds+=(--setenv XDG_SESSION_TYPE "x11")
  display_binds+=(--setenv QT_QPA_PLATFORM "xcb")
elif [ -n "$wayland_socket" ]; then
  display_binds+=(--ro-bind "$wayland_socket" "$wayland_socket")
fi

device_binds=()
for device_dir in /dev/dri /dev/snd; do
  [ -d "$device_dir" ] && device_binds+=(--dev-bind "$device_dir" "$device_dir")
done
sandbox_input_binds  # The controllers in the players' order
device_binds+=("${input_binds[@]}")
for nvidia_device in /dev/nvidia*; do
  [ -e "$nvidia_device" ] && device_binds+=(--dev-bind "$nvidia_device" "$nvidia_device")
done

# A controller connected while RetroArch runs: udev's notices don't reach a sandbox without the
# network (--unshare-net), so SDL watches /dev/input itself, as it does in Flatpak
controller_env=(--setenv SDL_JOYSTICK_DISABLE_UDEV 1)

vulkan_env=()
if [ -e /dev/nvidia0 ] && [ -f /usr/share/vulkan/icd.d/nvidia_icd.json ]; then
  vulkan_env+=(--setenv VK_ICD_FILENAMES /usr/share/vulkan/icd.d/nvidia_icd.json)
fi

# No save states (x86-64_setup's config/app/RetroArch/no-save-states.cfg): appended last, so that
# nothing turns them back on
no_save_states="/usr/local/share/x86-64-setup/retroarch/no-save-states.cfg"
# The PCs' settings that make the shared folder apply (config/app/RetroArch/pc-settings.cfg)
pc_settings="/usr/local/share/x86-64-setup/retroarch/pc-settings.cfg"
# The screen's (above), as the sandbox sees it: the app home is its /home/max
display_settings_inside="/home/max/${display_settings#"$app_home"/}"
ports_settings_inside="/home/max/${ports_settings#"$app_home"/}"
appended="$pc_settings|$display_settings_inside|$ports_settings_inside|$no_save_states"
if [ -f "$retroarch_launch_config" ]; then
  data_binds+=(--ro-bind "$retroarch_launch_config" "$retroarch_launch_config")
  appended="$pc_settings|$display_settings_inside|$ports_settings_inside|$retroarch_launch_config|$no_save_states"
fi
retroarch_args=(--appendconfig="$appended")

# `--ro-bind / /` below would also show the session's whole runtime directory:
# the real D-Bus socket, systemd's private socket, other applications'
# sockets. Cover it and put back only sound and a filtered bus; the display
# socket is added by display_binds.
sandbox_private_runtime_dir "RetroArch" "${sandbox_bus_desktop_rules[@]}"

exec bwrap \
  --ro-bind / / \
  --tmpfs /home \
  --bind "$app_home" /home/max \
  "${data_binds[@]}" \
  "${content_binds[@]}" \
  --dev /dev \
  "${device_binds[@]}" \
  "${vulkan_env[@]}" \
  "${controller_env[@]}" \
  --tmpfs /tmp \
  --tmpfs /dev/shm \
  --proc /proc \
  --unshare-net \
  --unshare-pid \
  --unshare-ipc \
  --unshare-uts \
  --unshare-cgroup \
  --hostname localhost \
  --cap-drop ALL \
  --new-session \
  "${runtime_dir_binds[@]}" \
  "${display_binds[@]}" \
  --die-with-parent \
  -- /usr/bin/retroarch "${retroarch_args[@]}" "$@"
