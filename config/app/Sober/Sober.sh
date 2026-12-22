#!/bin/bash
# Sober: Roblox (its Android build), from Flathub, the only place it is published. Everything of it is in
# ~/app/Sober: Flatpak's installation (flatpak/: the app, its runtime, the graphics drivers) and its own
# data (.var/app/org.vinegarhq.Sober: the login, the settings, what it unpacks). The game it downloads is on
# the USB SSD, in Roblox/, as the other launchers' games are. It sees these two folders of the machine only.
#
# The sandbox is Flatpak's (bubblewrap, and a filter on the session bus), not config/app/lib/sandbox.sh's:
# Sober is built against the runtime Flatpak puts in it. What it may use is said in full below, whatever a
# later version of it asks for.
#
#   Sober.sh [roblox: or roblox-player: link]
#   Sober.sh --update    install or update it, without starting it

set -euo pipefail

app_id="org.vinegarhq.Sober"
app_home="/home/max/app/Sober"
export FLATPAK_USER_DIR="$app_home/flatpak"
mkdir -p "$FLATPAK_USER_DIR"

# Flatpak keeps an app's data in ~/.var/app, and its caches in ~/.cache
export HOME="$app_home"
unset XDG_DATA_HOME XDG_CONFIG_HOME XDG_CACHE_HOME XDG_STATE_HOME

say() {
  echo "$1"
  notify-send --app-name=Sober --icon=applications-games Sober "$1" 2>/dev/null || true
}

installed() { flatpak --user info "$app_id" >/dev/null 2>&1; }

# The NVIDIA driver in the sandbox has to be the system's version
driver="$(cat /sys/module/nvidia/version 2>/dev/null || true)"
updated="$app_home/updated"  # When it was last updated, and for which driver

up_to_date() {
  installed && [ -n "$(find "$updated" -mtime -1 2>/dev/null)" ] && [ "$(cat "$updated")" = "$driver" ]
}

update() {
  flatpak --user remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo || return 1
  if installed; then
    timeout 300 flatpak --user update --assumeyes --noninteractive || return 1
  else
    say "Downloading Sober (about 1 GB, this once)..."
    flatpak --user install --assumeyes --noninteractive flathub "$app_id" || return 1
  fi
  echo "$driver" > "$updated"
}

# Once a day (it takes some seconds; Roblox refuses versions that are too old). Without network, it
# starts as it is.
if [ "${1:-}" = "--update" ] || ! up_to_date; then
  update || echo "Sober could not be updated." >&2
fi
if ! installed; then
  say "Sober could not be downloaded."
  exit 1
fi
[ "${1:-}" = "--update" ] && exit 0

# The game's folder: Sober's packages/ is a link to it (what it had there before is only the download)
drive="/home/max/mnt/USB_SSD_900GB"
game="$drive/Roblox"
if ! mountpoint -q "$drive"; then
  say "Roblox is on the USB SSD: plug it in."
  exit 1
fi
packages="$app_home/.var/app/$app_id/data/sober/packages"
mkdir -p "$game/packages" "$(dirname "$packages")"
[ -L "$packages" ] || rm -rf "$packages"
ln -sfn "$game/packages" "$packages"

# On the NVIDIA GPU where there is one (legion's), as sandbox_nvidia_binds does
gpu_args=()
if [ -e /dev/nvidia0 ]; then
  gpu_args=(
    --env=__NV_PRIME_RENDER_OFFLOAD=1
    --env=__VK_LAYER_NV_optimus=NVIDIA_only
    --env=__GLX_VENDOR_LIBRARY_NAME=nvidia
  )
fi

# Network, display, sound (the microphone too: PulseAudio has no way to leave it out), the GPU,
# controllers. ipc and devel (ptrace, in the sandbox only): Roblox doesn't start without them. The rest
# is refused by name, should a later version ask for it. (Not --sandbox: it hides the app's own data as
# well, so the login would be lost each time.)
exec flatpak run --user --die-with-parent --no-documents-portal \
  --nofilesystem=host:reset --filesystem="$game" \
  --nosocket=session-bus --nosocket=system-bus --nosocket=ssh-auth --nosocket=gpg-agent \
  --nosocket=pcsc --nosocket=cups \
  --nodevice=all \
  --share=network --share=ipc --allow=devel \
  --socket=wayland --socket=fallback-x11 --socket=pulseaudio \
  --device=dri --device=input \
  "${gpu_args[@]}" \
  "$app_id" "$@"
