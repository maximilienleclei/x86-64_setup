#!/bin/bash

set -euo pipefail

# Headscale is a network daemon, so keep the host network namespace shared.
# That lets it bind the host loopback listener that Caddy reverse-proxies while
# still giving it a private filesystem, PID, IPC, UTS, cgroup, and user view.
for path in /etc/headscale /var/lib/headscale /run/headscale; do
    if [ ! -e "$path" ]; then
        echo "Headscale sandbox requires $path" >&2
        exit 1
    fi
done

etc_binds=()
for path in \
    /etc/ca-certificates /etc/hosts /etc/ld.so.cache /etc/localtime \
    /etc/machine-id /etc/nsswitch.conf /etc/passwd /etc/protocols \
    /etc/resolv.conf /etc/services /etc/ssl
do
    [ -e "$path" ] && etc_binds+=(--ro-bind "$path" "$path")
done

share_binds=()
for path in /usr/share/zoneinfo; do
    [ -e "$path" ] && share_binds+=(--ro-bind "$path" "$path")
done

exec /usr/bin/bwrap \
    --clearenv \
    --setenv PATH /usr/bin \
    --setenv HOME /var/lib/headscale \
    --setenv USER headscale \
    --setenv LOGNAME headscale \
    --setenv LC_ALL en_CA.UTF-8 \
    --ro-bind /usr/lib /usr/lib \
    --dir /usr/bin \
    --ro-bind /usr/bin/headscale /usr/bin/headscale \
    --symlink /usr/lib /lib \
    --symlink /usr/lib /lib64 \
    --symlink /usr/bin /bin \
    --symlink /usr/bin /usr/sbin \
    --symlink /usr/bin /sbin \
    --ro-bind /etc/headscale /etc/headscale \
    "${etc_binds[@]}" \
    "${share_binds[@]}" \
    --bind /var/lib/headscale /var/lib/headscale \
    --dir /run \
    --bind /run/headscale /run/headscale \
    --symlink /run /var/run \
    --tmpfs /home \
    --tmpfs /root \
    --tmpfs /tmp \
    --dev /dev \
    --tmpfs /dev/shm \
    --tmpfs /sys \
    --proc /proc \
    --chdir /var/lib/headscale \
    --unshare-user \
    --unshare-pid \
    --unshare-ipc \
    --unshare-uts \
    --unshare-cgroup \
    --disable-userns \
    --cap-drop ALL \
    --die-with-parent \
    -- /usr/bin/headscale serve
