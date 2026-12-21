#!/bin/bash
# Signs the new image's boot files for Secure Boot. Run inside it, at the end of the build
# (build/s_sign_boot_files.py): sign_boot_files.sh <kernel package>
#
# - the normal kernel: with this machine's own key, made at the first build and kept in $KEYS;
# - systemd-boot and the EAC kernel: CachyOS signed them, and Easy Anti-Cheat accepts no other
#   signature beside it: they are only checked.
set -euo pipefail

KERNEL=$1
KEYS=/var/lib/x86-64-setup-secure-boot
CA=/usr/share/cachyos-eac/cachyos-eac-ca.crt
LOADER=/usr/lib/systemd/boot/efi/systemd-bootx64.efi.signed
CACHE=/var/cache/pacman/pkg

# -dd: it asks for one exact systemd release, which Arch's repositories may not be at yet (or
# be past). The file is a boot manager by itself: it needs nothing of the installed systemd.
pacman -Sdd --needed --noconfirm systemd-boot-cachyos-signed

# Only the check command of cachyos-settings: the package itself changes many system settings.
pacman -Swdd --noconfirm cachyos-settings
settings=$(pacman -Sddp --print-format %f cachyos-settings)
bsdtar -xf "$CACHE/$settings" -C / usr/bin/eac-status

install -d -m 700 "$KEYS"
if [ ! -s "$KEYS/db/db.key" ]; then
    sbctl create-keys
    for item in PK KEK db; do
        mv "/var/lib/sbctl/keys/$item" "$KEYS/"
    done
    mv /var/lib/sbctl/GUID "$KEYS/"
fi

modules=()
for base in /usr/lib/modules/*/pkgbase; do
    if [ "$(cat "$base")" = "$KERNEL" ]; then
        modules+=("$(dirname "$base")")
    fi
done
if [ "${#modules[@]}" -ne 1 ]; then
    echo "Expected one module tree of $KERNEL, found ${#modules[@]}" >&2
    exit 1
fi
# The module tree's copy too: the build checks that both are the same file.
image="${modules[0]}/vmlinuz"
if ! sbverify --cert "$KEYS/db/db.pem" "$image" >/dev/null 2>&1; then
    sbsign --key "$KEYS/db/db.key" --cert "$KEYS/db/db.pem" --output "$image.new" "$image"
    chmod 644 "$image.new"
    mv "$image.new" "$image"
fi
install -m 644 "$image" "/boot/vmlinuz-$KERNEL"

sbverify --cert "$KEYS/db/db.pem" "/boot/vmlinuz-$KERNEL"
for file in /boot/vmlinuz-linux-cachyos-eac "$LOADER"; do
    sbverify --cert "$CA" "$file"
    if [ "$(sbverify --list "$file" 2>/dev/null | grep -c '^signature')" -ne 1 ]; then
        echo "$file has a signature besides CachyOS's: Easy Anti-Cheat would refuse it" >&2
        exit 1
    fi
done
