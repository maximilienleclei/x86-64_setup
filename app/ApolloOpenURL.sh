#!/bin/sh
# xdg-open for Apollo, which runs in the group "input": the desktop portal
# refuses a caller of another group than the session's, so the call is made by
# a unit of the session.
exec systemd-run --user --quiet --collect -- /usr/local/bin/x86-64-setup-open-url "$@"
