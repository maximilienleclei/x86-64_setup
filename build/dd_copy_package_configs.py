from build.da_bootstrap_cachyos import bootstrap_cachyos_packages
from build.dc_generate_pacman_conf import generate_pacman_conf
from util.shell import build_path, run_cmd, write_file, HostName


def copy_package_configs(hostname: HostName) -> None:
    """Bootstrap and copy package manager configs to the build target."""
    build_root = build_path("/")
    bootstrap_cachyos_packages()
    run_cmd(f"mkdir -p {build_root}/etc/pacman.d")
    run_cmd(f"mkdir -p {build_root}/usr/share/pacman/keyrings")

    # The CachyOS files now come from verified packages downloaded during this
    # install, rather than from the distribution used to boot the live USB.
    # The Arch mirrorlist still comes from the live environment because it is
    # supplied by the Arch ISO and is not host-specific.
    run_cmd(f"cp /etc/pacman.d/cachyos* {build_root}/etc/pacman.d/")
    run_cmd(f"cp /etc/pacman.d/mirrorlist {build_root}/etc/pacman.d/")

    # Keyrings for package signature verification. The bootstrap populates the
    # live keyring with both Arch and CachyOS keys before this copy.
    run_cmd(
        f"cp /usr/share/pacman/keyrings/cachyos* "
        f"{build_root}/usr/share/pacman/keyrings/"
    )
    run_cmd(f"cp -a /etc/pacman.d/gnupg {build_root}/etc/pacman.d/")
    # makepkg builds run pacman as the unprivileged user for dependency and
    # repository checks before sudo performs the package installation. Keep
    # the keyring root-owned and non-writable, but expose its public data so
    # those checks can verify repository signatures without trying to import
    # an already-present key into an inaccessible keyring.
    run_cmd(f"chmod 755 {build_root}/etc/pacman.d/gnupg")
    run_cmd(
        f"find {build_root}/etc/pacman.d/gnupg -maxdepth 1 -type f "
        "\\( -name 'pubring.gpg' -o -name 'pubring.kbx' -o -name 'trustdb.gpg' "
        "-o -name 'gpg.conf' -o -name 'dirmngr.conf' -o -name 'gpg-agent.conf' \\) "
        "-exec chmod a+r {} +"
    )

    # DNS resolution
    run_cmd(f"cp /etc/resolv.conf {build_root}/etc/resolv.conf")

    # Generate and write pacman.conf
    pacman_conf = generate_pacman_conf(hostname)
    write_file(build_path("/etc/pacman.conf"), pacman_conf)
