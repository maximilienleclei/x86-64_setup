#!/bin/bash
# Make the Tailscale tray draw its icon again, a while after it started.
#
# `tailscale systray` (1.104) sets its grey "disconnected" icon first, then the
# icon of the current state; on a session's start the second one can be lost,
# and the tray then shows grey dots while it is connected (its title says so),
# until something changes. A change of a preference makes it draw again: the
# update check is turned off and back to what it was. The user is Tailscale's
# operator (the service's ExecStartPre), which may change preferences.

set -euo pipefail

sleep 15
check=$(tailscale debug prefs | grep -A2 '"AutoUpdate"' | grep -o '"Check": [a-z]*' | grep -o '[a-z]*$')
[ "$check" = true ] || [ "$check" = false ] || exit 0
other=$([ "$check" = true ] && echo false || echo true)
tailscale set --update-check="$other"
tailscale set --update-check="$check"
