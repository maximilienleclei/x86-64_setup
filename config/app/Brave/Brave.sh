#!/bin/bash

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

mkdir -p ~/app/Brave

# All Brave launches share one per-user runtime directory so Chromium's
# SingletonSocket remains reachable when a second wrapper invocation opens a
# URL (for example, when Codex starts an OAuth login).
brave_runtime_dir="${XDG_RUNTIME_DIR:-$HOME/app/Brave/.runtime}/brave"
mkdir -p "$brave_runtime_dir"
chmod 700 "$brave_runtime_dir"

# Remove stale profile locks only when no Brave process is running. The
# /opt/brave-bin fallback also detects Brave through bubblewrap's host-side
# command line when the process name is namespace-local.
profile_dir="$HOME/app/Brave/.config/BraveSoftware/Brave-Browser"
brave_is_running() {
  pgrep -u "$UID" -x brave >/dev/null 2>&1 ||
    pgrep -u "$UID" -f '[/]opt/brave-bin/brave' >/dev/null 2>&1
}
if ! brave_is_running; then
  for singleton in \
    "$profile_dir/SingletonLock" \
    "$profile_dir/SingletonCookie" \
    "$profile_dir/SingletonSocket"; do
    [ -L "$singleton" ] && rm -f -- "$singleton"
  done
fi

# Resolve all shared library dependencies via ldd
# Include Qt plugins, Mesa GBM backends, and PulseAudio in the resolution
mapfile -t libs < <(
  ldd /opt/brave-bin/brave /opt/brave-bin/*.so /usr/bin/gdbus /usr/bin/bash \
      /usr/lib/gbm/*.so \
      /usr/lib/libvulkan_*.so \
      /usr/lib/libpulse.so.0 \
      /usr/lib/pulseaudio/libpulsecommon-*.so \
      2>/dev/null \
    | grep -oP '=> \K/usr/lib[^ ]+' | sort -u
)

# Libraries loaded via dlopen (not caught by ldd)
for lib in \
  /usr/lib/libwayland-client.so.0 \
  /usr/lib/libwayland-cursor.so.0 \
  /usr/lib/libwayland-egl.so.1 \
  /usr/lib/libpipewire-0.3.so.0 \
  /usr/lib/libvulkan.so.1 \
  /usr/lib/libvulkan_*.so \
  /usr/lib/libsoftokn3.so \
  /usr/lib/libfreebl3.so \
  /usr/lib/libfreeblpriv3.so \
  /usr/lib/libsqlite3.so.0 \
  /usr/lib/libEGL_mesa.so.0 \
  /usr/lib/libGLX_mesa.so.0 \
  /usr/lib/libnssckbi.so \
  /usr/lib/libpulse.so.0 \
  /usr/lib/libpulse-mainloop-glib.so.0 \
; do
  [ -f "$lib" ] && libs+=("$lib")
done

# Build --ro-bind args for each library
lib_binds=()
for lib in "${libs[@]}"; do
  lib_binds+=(--ro-bind "$lib" "$lib")
done

# Bind the system font directories used by Fontconfig's aliases and fallback
# rules, while still keeping unrelated host paths out of the sandbox.
font_binds=()
for dir in Adwaita TTF gnu-free liberation noto noto-cjk; do
  [ -d "/usr/share/fonts/$dir" ] && font_binds+=(--ro-bind "/usr/share/fonts/$dir" "/usr/share/fonts/$dir")
done

# Brave reads managed policies from /etc/brave/policies/managed. Expose the
# generated policy directory inside the sandbox when the setup has installed it.
brave_policy_binds=()
if [ -d /etc/brave/policies/managed ]; then
  brave_policy_binds+=(--ro-bind /etc/brave/policies/managed /etc/brave/policies/managed)
fi

# WebGPU runs on Vulkan: the loader (libvulkan.so.1) finds the drivers
# (libvulkan_*.so, bound above) through their manifests in icd.d.
# The Vulkan feature flag stays off: under --ozone-platform=wayland its
# compositing leaks dmabuf fds until the GPU process dies of EMFILE (in
# minutes), so WebGPU gets no hardware adapter until Chromium supports it.
vulkan_binds=()
[ -d /usr/share/vulkan/icd.d ] && vulkan_binds+=(--ro-bind /usr/share/vulkan/icd.d /usr/share/vulkan/icd.d)

# Dynamically resolve GPU sysfs paths
# drmGetDevices2() needs symlinks intact in /sys/dev/char and /sys/class/drm,
# so bind whole directories rather than individual symlink entries
gpu_binds=()
[ -d /sys/dev ] && gpu_binds+=(--ro-bind /sys/dev /sys/dev)
[ -d /sys/class/drm ] && gpu_binds+=(--ro-bind /sys/class/drm /sys/class/drm)
[ -d /sys/bus/pci ] && gpu_binds+=(--ro-bind /sys/bus/pci /sys/bus/pci)
for card in /sys/class/drm/card[0-9]*; do
  [ -e "$card" ] || continue
  dev_path=$(readlink -f "$card/device")
  [ -d "$dev_path" ] && gpu_binds+=(--ro-bind "$dev_path" "$dev_path")
done

# Create sanitized /proc files to prevent hardware fingerprinting
proc_dir=$(mktemp -d)
trap 'rm -rf "$proc_dir"' EXIT

cat > "$proc_dir/cpuinfo" << 'EOF'
processor	: 0
vendor_id	: GenuineIntel
model name	: Intel Core Processor
cpu MHz		: 2000.000
cache size	: 8192 KB
cpu cores	: 4
flags		: fpu vme de pse tsc msr pae mce cx8 apic sep mtrr pge mca cmov pat pse36 clflush mmx fxsr sse sse2 ht syscall nx rdtscp lm
EOF
for i in 1 2 3; do
  sed "s/^processor.*/processor\t: $i/" "$proc_dir/cpuinfo" >> "$proc_dir/cpuinfo.tmp"
done
cat "$proc_dir/cpuinfo.tmp" >> "$proc_dir/cpuinfo" && rm "$proc_dir/cpuinfo.tmp"

cat > "$proc_dir/meminfo" << 'EOF'
MemTotal:        8192000 kB
MemFree:         4096000 kB
MemAvailable:    6144000 kB
EOF

echo "Linux version 6.1.0 (builder@localhost) (gcc 13.0.0) #1 SMP PREEMPT_DYNAMIC" > "$proc_dir/version"
echo "6.1.0" > "$proc_dir/osrelease"

# Fake /proc/stat — must show exactly 4 CPUs to match faked cpuinfo
cat > "$proc_dir/stat" << 'EOF'
cpu  10000 0 5000 400000 0 0 0 0 0 0
cpu0 2500 0 1250 100000 0 0 0 0 0 0
cpu1 2500 0 1250 100000 0 0 0 0 0 0
cpu2 2500 0 1250 100000 0 0 0 0 0 0
cpu3 2500 0 1250 100000 0 0 0 0 0 0
intr 0
ctxt 0
btime 1700000000
processes 1000
procs_running 1
procs_blocked 0
EOF

echo "3600.00 14000.00" > "$proc_dir/uptime"
echo "0.25 0.20 0.15 1/200 100" > "$proc_dir/loadavg"

# Fake /proc/diskstats — single generic disk
echo "   8       0 sda 0 0 0 0 0 0 0 0 0 0 0" > "$proc_dir/diskstats"

cat > "$proc_dir/filesystems" << 'EOF'
nodev	sysfs
nodev	tmpfs
nodev	proc
nodev	devtmpfs
	ext4
EOF

# bubblewrap 0.12 exposes /proc/mounts as a procfs symlink and rejects a bind
# mount over it. Keep the kernel-provided mount view while sanitizing the
# regular proc files below.
# Fake /sys/devices/system/cpu tree (must match 4-core cpuinfo)
mkdir -p "$proc_dir/cpu"
echo "0-3" > "$proc_dir/cpu/online"
echo "0-3" > "$proc_dir/cpu/possible"
echo "0-3" > "$proc_dir/cpu/present"
for i in 0 1 2 3; do
  mkdir -p "$proc_dir/cpu/cpu$i/cpufreq"
  echo "2000000" > "$proc_dir/cpu/cpu$i/cpufreq/scaling_cur_freq"
  echo "2000000" > "$proc_dir/cpu/cpu$i/cpufreq/scaling_max_freq"
  echo "800000" > "$proc_dir/cpu/cpu$i/cpufreq/scaling_min_freq"
done


# Fontconfig config limited to the font directories exposed above, while
# retaining the host's generic-family aliases and fallback preferences.
cat > "$proc_dir/fonts.conf" << 'FONTEOF'
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">
<fontconfig>
  <dir>/usr/share/fonts/noto</dir>
  <dir>/usr/share/fonts/noto-cjk</dir>
  <dir>/usr/share/fonts/Adwaita</dir>
  <dir>/usr/share/fonts/TTF</dir>
  <dir>/usr/share/fonts/gnu-free</dir>
  <dir>/usr/share/fonts/liberation</dir>
  <include ignore_missing="yes">/etc/fonts/conf.d</include>
  <cachedir>/tmp/fontconfig-cache</cachedir>
</fontconfig>
FONTEOF

# Dynamically resolve webcam devices
webcam_binds=()
for vid in /dev/video*; do
  [ -e "$vid" ] && webcam_binds+=(--dev-bind "$vid" "$vid")
done

downloads_binds=()
if [ -d /home/max/Downloads ]; then
  downloads_binds+=(--bind /home/max/Downloads /home/max/Downloads)
fi

# Avoid reusing Chromium's cached HTTP/3 path on networks where QUIC/IPv6 is unreliable.
# Filtered session bus (config/app/lib/sandbox.sh). Passwords are stored by Brave
# itself (--password-store=basic), so there is no wallet access.
sandbox_session_bus "Brave" "${sandbox_bus_desktop_rules[@]}"
# A link to an app (zaap://, steam://...) opens it outside, through the desktop portal
sandbox_url_opener_binds

exec bwrap \
  --clearenv \
  --setenv PATH /usr/bin \
  --setenv XDG_RUNTIME_DIR "$XDG_RUNTIME_DIR" \
  --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY" \
  --setenv HOME /home/max \
  --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=$XDG_RUNTIME_DIR/bus" \
  --setenv TZ UTC \
  --setenv LC_ALL en_US.UTF-8 \
  "${lib_binds[@]}" \
  --ro-bind /usr/lib/ld-linux-x86-64.so.2 /usr/lib/ld-linux-x86-64.so.2 \
  --ro-bind /usr/lib/dri /usr/lib/dri \
  --ro-bind /usr/lib/gbm /usr/lib/gbm \
  --ro-bind /usr/lib/alsa-lib /usr/lib/alsa-lib \
  --ro-bind /usr/lib/locale /usr/lib/locale \
  --ro-bind /usr/lib/pipewire-0.3 /usr/lib/pipewire-0.3 \
  --ro-bind /usr/lib/spa-0.2 /usr/lib/spa-0.2 \
  --ro-bind /opt/brave-bin /opt/brave-bin \
  --ro-bind /dev/null /opt/brave-bin/libqt6_shim.so \
  --ro-bind /dev/null /opt/brave-bin/libqt5_shim.so \
  --symlink /usr/lib /lib \
  --symlink /usr/lib /lib64 \
  --ro-bind /usr/bin/bash /usr/bin/bash \
  --ro-bind /usr/bin/env /usr/bin/env \
  --symlink bash /usr/bin/sh \
  --ro-bind /usr/bin/gdbus /usr/bin/gdbus \
  "${url_opener_binds[@]}" \
  --symlink /usr/bin /bin \
  "${font_binds[@]}" \
  --ro-bind /usr/share/icons/hicolor /usr/share/icons/hicolor \
  --ro-bind /usr/share/mime /usr/share/mime \
  --ro-bind /usr/share/alsa /usr/share/alsa \
  --ro-bind /etc/alsa/conf.d /etc/alsa/conf.d \
  --ro-bind /etc/fonts/conf.d /etc/fonts/conf.d \
  --ro-bind /usr/share/fontconfig /usr/share/fontconfig \
  --ro-bind /usr/share/glvnd /usr/share/glvnd \
  --ro-bind /usr/share/libdrm /usr/share/libdrm \
  "${vulkan_binds[@]}" \
  --ro-bind /usr/share/X11/xkb /usr/share/X11/xkb \
  --ro-bind "$proc_dir/fonts.conf" /etc/fonts/fonts.conf \
  --ro-bind /usr/share/zoneinfo/UTC /etc/localtime \
  --ro-bind /etc/resolv.conf /etc/resolv.conf \
  --ro-bind /etc/ssl /etc/ssl \
  --ro-bind /etc/ca-certificates /etc/ca-certificates \
  "${brave_policy_binds[@]}" \
  --bind /home/max/app/Brave /home/max \
  "${downloads_binds[@]}" \
  --bind "$brave_runtime_dir" /tmp \
  --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" \
  --ro-bind "$XDG_RUNTIME_DIR/pipewire-0" "$XDG_RUNTIME_DIR/pipewire-0" \
  --ro-bind "$XDG_RUNTIME_DIR/pulse" "$XDG_RUNTIME_DIR/pulse" \
  "${session_bus_binds[@]}" \
  --ro-bind /run/dbus/system_bus_socket /run/dbus/system_bus_socket \
  --dev /dev \
  --dev-bind /dev/dri /dev/dri \
  "${webcam_binds[@]}" \
  --tmpfs /dev/shm \
  --tmpfs /sys \
  "${gpu_binds[@]}" \
  --ro-bind "$proc_dir/cpu" /sys/devices/system/cpu \
  --proc /proc \
  --ro-bind "$proc_dir/cpuinfo" /proc/cpuinfo \
  --ro-bind "$proc_dir/meminfo" /proc/meminfo \
  --ro-bind "$proc_dir/version" /proc/version \
  --ro-bind "$proc_dir/osrelease" /proc/sys/kernel/osrelease \
  --ro-bind "$proc_dir/stat" /proc/stat \
  --ro-bind "$proc_dir/uptime" /proc/uptime \
  --ro-bind "$proc_dir/loadavg" /proc/loadavg \
  --ro-bind "$proc_dir/diskstats" /proc/diskstats \
  --ro-bind "$proc_dir/filesystems" /proc/filesystems \
  --unshare-pid \
  --unshare-ipc \
  --unshare-uts \
  --unshare-cgroup \
  --hostname localhost \
  --cap-drop ALL \
  --new-session \
  --die-with-parent \
  -- /opt/brave-bin/brave --ozone-platform=wayland --password-store=basic --force-dark-mode --disable-quic --enable-unsafe-webgpu --enable-features=WebUIDarkMode "$@"
