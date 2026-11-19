# shellcheck shell=bash
# The helpers that source this file set the variables it reads (cache_root,
# source_version, ...), which shellcheck cannot see from here.
# shellcheck disable=SC2154
#
# Shared by the patched package helpers. The pacman cache is persisted by setup.
# Call after source_version and target_version have been resolved.
patched_cache_dependencies() {
    local roots tree dependency
    local -a packages=()
    # Read only our shipped recipe in a subshell so its variables/functions do
    # not replace the helper's current source and target version variables.
    roots=$(bash -c 'source "$1"; printf "%s\n" "${depends[@]}" "${makedepends[@]}"' \
        bash "$pkgbuild_template") || return 1
    roots=$(printf '%s\n' "$cache_package" base-devel cmake "$roots" | LC_ALL=C sort -u)
    for dependency in $roots; do
        # pactree uses the installed database and resolves virtual providers.
        dependency=${dependency%%[\<\>\=]*}
        tree=$(pactree --unique "$dependency") || return 1
        [[ -n "$tree" ]] || return 1
        while IFS= read -r dependency; do
            packages+=("$dependency")
        done <<< "$tree"
    done
    pacman -Q "${packages[@]}" | LC_ALL=C sort -u
}

patched_cache_key() {
    {
        printf '%s\n' "$cache_package" "$source_version"
        sha256sum "$patch_file" "$pkgbuild_template" "$0" "${BASH_SOURCE[0]}" || return 1
        uname -m || return 1
        # Native compiler flags can produce host-specific binaries. GCC wraps
        # --help to the terminal width (COLUMNS, else the terminal on stdin),
        # so pin both: the key must not depend on the window the build ran in.
        COLUMNS=80 gcc -march=native -Q --help=target < /dev/null || return 1
        for config in /etc/makepkg.conf /etc/makepkg.conf.d/*.conf \
            "/home/$build_user/.makepkg.conf"; do
            if [[ -f "$config" ]]; then
                sha256sum "$config" || return 1
            fi
        done
        # Include the runtime/build dependency closure and build toolchain,
        # rather than unrelated applications installed in the build root.
        # Normalize our patched versions to upstream versions so a cache key
        # stays stable whether this helper runs in a fresh build or via a hook.
        patched_cache_dependencies | while read -r package version; do
            # Every patched package helper, and nothing else, writes a state
            # file named after its package.
            if [[ -r "/var/lib/arch-setup/$package.state" ]]; then
                local upstream='' patch='' rebuilt=''
                # shellcheck disable=SC2034  # positional field
                IFS='|' read -r upstream patch rebuilt _ < "/var/lib/arch-setup/$package.state" || true
                if [[ "$version" == "$rebuilt" ]]; then
                    version="$upstream"
                fi
            fi
            printf '%s %s\n' "$package" "$version"
        done | LC_ALL=C sort
    } | sha256sum | cut -d' ' -f1
}

patched_cache_restore() {
    local expected actual metadata
    [[ -f "$cache_entry/package.pkg.tar" && -f "$cache_entry/sha256" ]] || return 1
    expected=$(cat "$cache_entry/sha256")
    actual=$(sha256sum "$cache_entry/package.pkg.tar" | cut -d' ' -f1)
    [[ "$expected" == "$actual" ]] || return 1
    metadata=$(pacman -Qp "$cache_entry/package.pkg.tar" 2>/dev/null) || return 1
    [[ "$metadata" == "$cache_package $target_version" ]] || return 1
    log "reusing cached patched $cache_package $target_version"
    return 0
}

patched_cache_store() {
    local staging
    install -d -m 0755 "$cache_root" || return 1
    staging=$(mktemp -d "$cache_root/.publish.XXXXXXXX") || return 1
    install -m 0644 "$package_file" "$staging/package.pkg.tar" || return 1
    sha256sum "$staging/package.pkg.tar" | cut -d' ' -f1 > "$staging/sha256" || return 1
    # A corrupt entry is replaced only after a successful build and install.
    if [[ -d "$cache_entry" ]]; then
        mv "$cache_entry" "$staging/previous" || return 1
    fi
    mv "$staging" "$cache_entry"
}

patched_cache_state() {
    printf '%s|%s|%s|%s\n' "$source_version" "$patch_hash" "$target_version" "$cache_key" > "$state_file.tmp"
    chmod 0644 "$state_file.tmp"
    mv "$state_file.tmp" "$state_file"
}
