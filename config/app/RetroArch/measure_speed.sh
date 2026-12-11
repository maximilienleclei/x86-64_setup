#!/bin/bash
# Usage: bash config/app/RetroArch/measure_speed.sh <core> <game> [<preset>]
#   <core>: the core's name in config/emulator.toml (snes9x, mame, ...)
#   <game>: its path under ~/consume/play/digital/content ("19901121 Super Famicom/Chrono Trigger.sfc")
#   <preset>: a preset to try instead of the one in place, written as those of
#     config/app/RetroArch/shared/ (its shaders by ../shaders/shaders_slang/... or
#     ../../shaders/shaders_slang/...); the shared folder is left as it is
#
# Whether this PC holds a platform at full speed with its shader preset (doc/RECIPES.md, "Choose
# a platform's look in RetroArch"): runs the game in RetroArch through its launcher, uncapped
# (vsync and audio sync off), for 120 and for 1920 frames, and prints the frame rate the
# difference gives, startup and shader compiling left out. Full speed with no dips: 25% above the
# game's own rate, 75 for a 60 Hz game (doc/retroarch-trials/README.md). Run from the checkout,
# not installed. RetroArch goes fullscreen on this machine's screen for the two runs.
set -euo pipefail
core=/usr/lib/libretro/$1_libretro.so
game="/home/max/consume/play/digital/content/$2"
app_home=/home/max/app/RetroArch
# The launcher binds its app home over /home/max: this file is /home/max/measure-speed.cfg there
# The saves (and the cores' own files kept with them: MAME's nvram, Dolphin's) go to the sandbox's
# private /tmp, gone when it closes: a run must never write a save, which syncs to every device
# RetroArch writes its retroarch.cfg on exit: these must not stay there (config_save_on_exit off for the run)
printf 'video_vsync = "false"\naudio_sync = "false"\nvideo_fullscreen = "true"\nsavefile_directory = "/tmp"\nsavestate_directory = "/tmp"\nconfig_save_on_exit = "false"\n' \
  > "$app_home/measure-speed.cfg"
trap 'rm -f "$app_home/measure-speed.cfg"' EXIT
# The launcher's own appended settings come first: a second --appendconfig replaces its list
appended="/usr/local/share/x86-64-setup/retroarch/pc-settings.cfg"
launch_config=/home/max/consume/play/digital/app/RetroArch/retroarch-launch.cfg
if [ -f "$launch_config" ]; then
  appended="$appended|$launch_config"
fi
appended="$appended|/usr/local/share/x86-64-setup/retroarch/no-save-states.cfg|/home/max/measure-speed.cfg"
shader_args=()
if [ -n "${3:-}" ]; then
  # A copy in the app home, its shaders named by their full path in the shared folder
  sed -E 's#"(\.\./)+shaders/shaders_slang/#"/home/max/consume/play/digital/app/RetroArch/shaders/shaders_slang/#' \
    "$3" > "$app_home/measure-speed.slangp"
  trap 'rm -f "$app_home/measure-speed.cfg" "$app_home/measure-speed.slangp"' EXIT
  shader_args=(--set-shader /home/max/measure-speed.slangp)
fi

seconds_for() {
  local start
  start=$(date +%s.%N)
  # The user's real home and folders, whatever this shell's are (an agent's may differ)
  if ! env -u XDG_CONFIG_HOME -u XDG_DATA_HOME -u XDG_CACHE_HOME -u XDG_STATE_HOME HOME=/home/max \
    timeout 600 /usr/local/bin/x86-64-setup-retroarch -L "$core" "$game" \
    --appendconfig="$appended" "${shader_args[@]}" --max-frames="$1" >/dev/null 2>&1 </dev/null; then
    echo "RetroArch did not run $2 to the end: start it by hand with --verbose to see why" >&2
    exit 1
  fi
  python3 -c "import time; print(time.time() - $start)"
}
short=$(seconds_for 120 "$2")
long=$(seconds_for 1920 "$2")
# A light core runs 1800 frames in well under a second: the difference stays above zero
# Only the numbers go through Python: a game's name may hold a quote (Yoshi's Island)
fps=$(python3 -c "print(f'{1800 / max($long - $short, 0.001):.1f}')")
echo "$1 $fps fps ($2${3:+, $3})"
