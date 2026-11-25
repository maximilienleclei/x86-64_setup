#!/bin/bash
# Runs the tools that need root from a checkout in Proton Drive, which root
# cannot read (FUSE shows a mount only to the user who made it):
#
#   bash build.sh update                  sudo python build.py update
#   bash build.sh home-files              sudo python sync_home_files.py
#   bash build.sh change-password [setup] sudo python change_password.py [setup]
#
# The checkout and secrets/ are copied into a private folder on the local
# disk, the tool runs there, and what it changed in secrets/ is copied back.
set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then
    echo "Run this without sudo: root cannot read Proton Drive." >&2
    exit 1
fi
case "${1:-}" in
    update)          tool=(build.py update) ;;
    home-files)      tool=(sync_home_files.py) ;;
    change-password) tool=(change_password.py "${@:2}") ;;
    *) sed -n '2,10s/^# \{0,1\}//p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac

source_dir="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
if [ ! -d "$source_dir/secrets" ] && [ "${X86_64_SETUP_NO_SECRETS:-}" != 1 ]; then
    echo "$source_dir/secrets is missing: is Proton Drive mounted and this the main checkout?" >&2
    echo "To go on without it: X86_64_SETUP_NO_SECRETS=1" >&2
    exit 1
fi

# A build from a half-written or half-synced checkout would miss files: what it
# copies must be a commit, before and after the copy. (No optional locks: git
# status would write the index, which another machine may be using.)
require_commit() {
    [ "${tool[0]}" != build.py ] || [ "${X86_64_SETUP_UNCOMMITTED:-}" = 1 ] && return
    if [ -n "$(git --no-optional-locks -C "$source_dir" status --porcelain)" ]; then
        echo "$source_dir has uncommitted changes (or Proton Drive is still syncing it):" >&2
        git --no-optional-locks -C "$source_dir" status --short >&2
        echo "To build them anyway: X86_64_SETUP_UNCOMMITTED=1" >&2
        exit 1
    fi
    git -C "$source_dir" rev-parse HEAD
}

commit="$(require_commit)"
work="$(mktemp -d /var/tmp/x86-64-setup-checkout.XXXXXX)" # mktemp: mode 0700
# shellcheck disable=SC2329 # called by the trap
cleanup() {
    sudo chown -R "$(id -u):$(id -g)" "$work" && rm -rf "$work"
}
trap cleanup EXIT
mkdir "$work/checkout"

# Tracked and new files as they are now, without what .gitignore leaves out.
(cd "$source_dir" && git ls-files -z --cached --others --exclude-standard --deduplicate |
    while IFS= read -r -d '' file; do [ -e "$file" ] && printf '%s\0' "$file"; done |
    tar --create --null --files-from=- --file=-) | tar --extract --directory "$work/checkout"
# Proton Drive keeps no executable bit: from git's index.
(cd "$source_dir" && git ls-files --stage -z) |
    while IFS=$'\t' read -r -d '' stage file; do
        if [[ "$stage" == 100755* && -f "$work/checkout/$file" ]]; then
            chmod +x "$work/checkout/$file"
        fi
    done
if [ "$(require_commit)" != "$commit" ]; then
    echo "$source_dir changed while it was copied: start again." >&2
    exit 1
fi
if [ -d "$source_dir/secrets" ]; then
    cp -r "$source_dir/secrets" "$work/checkout/secrets"
    chmod -R go= "$work/checkout/secrets"
fi

status=0
# A caller's strict umask would make the new system unreadable to its users.
(umask 022 && cd "$work/checkout" && sudo python "${tool[@]}") || status=$?

# Also after a failure: a password change may be half way through.
if [ -d "$work/checkout/secrets" ]; then
    sudo chown -R "$(id -u):$(id -g)" "$work/checkout/secrets"
    while IFS= read -r -d '' file; do
        if ! cmp -s "$work/checkout/secrets/$file" "$source_dir/secrets/$file"; then
            mkdir -p "$(dirname "$source_dir/secrets/$file")"
            cp "$work/checkout/secrets/$file" "$source_dir/secrets/$file"
            echo "Updated secrets/$file"
        fi
    done < <(cd "$work/checkout/secrets" && find . -type f -printf '%P\0')
fi
exit "$status"
