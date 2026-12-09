#!/bin/bash
# At boot, before the session: remove the links that build/ma_rename_app_homes.py
# left at the old names of renamed ~/app homes, for the programs of the
# system that was still running during the build. Only links: a real folder
# with an old name is left alone.
set -euo pipefail

app_dir=/home/max/app
while IFS= read -r old; do
    [ -n "$old" ] || continue
    if [ -L "$app_dir/$old" ]; then
        rm -- "$app_dir/$old"
    fi
done < /etc/x86-64-setup/renamed-app-homes
