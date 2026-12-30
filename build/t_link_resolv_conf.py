"""Step t: /etc/resolv.conf becomes systemd-resolved's own file, through a link.

The build gives the new system a plain copy of the build machine's file
(``dd_copy_package_configs``). NetworkManager rewrites a plain file with what
it knows, which lacks the tailnet's search domain: Tailscale tells
systemd-resolved, not NetworkManager. Programs outside a sandbox don't mind
(``nss-resolve`` asks systemd-resolved itself), but a sandboxed app reads
/etc/resolv.conf, and finds no ``desktop``, only
``desktop.tailnet.leclei.net``. Behind a link, NetworkManager leaves the file to
systemd-resolved, whose stub file has the search domains.

The link is made last, once nothing runs in the new system any more:
arch-chroot mounts the build machine's file over /etc/resolv.conf, and over a
link to /run it would mount onto the build machine's own /run instead, leaving
the commands in the new system without DNS.
"""

from pathlib import Path

from util.shell import build_path, remove_path

STUB = "/run/systemd/resolve/stub-resolv.conf"


def t_link_resolv_conf() -> None:
    """Make /etc/resolv.conf a link to systemd-resolved's stub file."""
    link = build_path("/etc/resolv.conf")
    remove_path(link)
    link.symlink_to(Path(STUB))
