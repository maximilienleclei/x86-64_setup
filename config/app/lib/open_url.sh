#!/bin/sh
# xdg-open replacement for sandboxed apps: asks the desktop portal to open a
# link or a file with the user's default application, outside the sandbox.
#
# Installed as /usr/local/bin/x86-64-setup-open-url; launchers bind it over
# /usr/bin/xdg-open (sandbox_url_opener_binds in config/app/lib/sandbox.sh). The
# sandbox needs /usr/bin/gdbus and may talk to org.freedesktop.portal.Desktop.

target=$1
[ -n "$target" ] || exit 2

portal_call() {
    method=$1
    shift
    /usr/bin/gdbus call \
        --session \
        --dest org.freedesktop.portal.Desktop \
        --object-path /org/freedesktop/portal/desktop \
        --method "org.freedesktop.portal.OpenURI.$method" \
        --timeout 5 \
        "$@" >/dev/null
}

case "$target" in
    file://*)
        # The portal takes local files as an open descriptor, not as a URI.
        # Paths with percent-escapes are passed on unchanged and fail there.
        file=${target#file://}
        file=/${file#*/}
        ;;
    /*) file=$target ;;
    *) file= ;;
esac

if [ -n "$file" ]; then
    [ -r "$file" ] || exit 2
    portal_call OpenFile "" 3 "{}" 3<"$file"
else
    portal_call OpenURI "" "$target" "{}"
fi
