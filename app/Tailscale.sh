#!/bin/bash

set -euo pipefail

# tailscaled is a privileged network daemon. Keep the host network namespace
# shared so it can create the TUN interface and manage host routes/firewall
# state, while restricting its filesystem and process view with bubblewrap.
for path in /var/lib/tailscale /run/tailscale /dev/net/tun; do
    if [ ! -e "$path" ]; then
        echo "Tailscale sandbox requires $path" >&2
        exit 1
    fi
done

etc_binds=()
for path in \
    /etc/ca-certificates /etc/hosts /etc/ld.so.cache /etc/localtime \
    /etc/machine-id /etc/nsswitch.conf /etc/passwd /etc/protocols \
    /etc/resolv.conf /etc/services /etc/ssl /etc/tailscale
do
    [ -e "$path" ] && etc_binds+=(--ro-bind "$path" "$path")
done

share_binds=()
for path in /usr/share/zoneinfo /usr/share/ca-certificates; do
    [ -e "$path" ] && share_binds+=(--ro-bind "$path" "$path")
done

runtime_dirs=(--dir /run/dbus --dir /run/systemd)
runtime_binds=()
for path in /run/dbus/system_bus_socket /run/systemd/notify /run/systemd/resolve; do
    [ -e "$path" ] && runtime_binds+=(--ro-bind "$path" "$path")
done

notify_env=()
if [ -n "${NOTIFY_SOCKET:-}" ]; then
    notify_env=(--setenv NOTIFY_SOCKET "$NOTIFY_SOCKET")
fi

tailscaled_args=(
    --state=/var/lib/tailscale/tailscaled.state
    --statedir=/var/lib/tailscale
    --socket=/run/tailscale/tailscaled.sock
    --port="${PORT:-0}"
)
if [ -n "${FLAGS:-}" ]; then
    read -r -a extra_flags <<< "$FLAGS"
    tailscaled_args+=("${extra_flags[@]}")
fi

exec /usr/bin/bwrap \
    --clearenv \
    --setenv PATH /usr/bin \
    --setenv HOME /var/lib/tailscale \
    --setenv USER root \
    --setenv LOGNAME root \
    --setenv LC_ALL en_CA.UTF-8 \
    "${notify_env[@]}" \
    --ro-bind /usr/lib /usr/lib \
    --dir /usr/bin \
    --ro-bind /usr/bin/tailscaled /usr/bin/tailscaled \
    --symlink /usr/lib /lib \
    --symlink /usr/lib /lib64 \
    --symlink /usr/bin /bin \
    --symlink /usr/bin /usr/sbin \
    --symlink /usr/bin /sbin \
    "${etc_binds[@]}" \
    "${share_binds[@]}" \
    --bind /var/lib/tailscale /var/lib/tailscale \
    --dir /run \
    "${runtime_dirs[@]}" \
    "${runtime_binds[@]}" \
    --bind /run/tailscale /run/tailscale \
    --symlink /run /var/run \
    --tmpfs /home \
    --tmpfs /root \
    --tmpfs /tmp \
    --dev /dev \
    --dir /dev/net \
    --dev-bind /dev/net/tun /dev/net/tun \
    --ro-bind /sys /sys \
    --proc /proc \
    --unshare-pid \
    --unshare-ipc \
    --unshare-uts \
    --unshare-cgroup \
    --cap-drop ALL \
    --cap-add CAP_NET_ADMIN \
    --cap-add CAP_NET_RAW \
    --die-with-parent \
    -- /usr/bin/tailscaled "${tailscaled_args[@]}"
