#!/bin/sh

url=$1
[ -n "$url" ] || exit 2

exec /usr/bin/gdbus call \
  --session \
  --dest org.freedesktop.portal.Desktop \
  --object-path /org/freedesktop/portal/desktop \
  --method org.freedesktop.portal.OpenURI.OpenURI \
  "" "$url" "{}" >/dev/null
