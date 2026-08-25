"""Resilient OpenPGP keyserver configuration for the installer."""

from pathlib import Path

from util.shell import write_file


# Keep signature verification enabled while allowing a transient outage or a
# broken route to one keyserver to fail over to another. The final entry also
# gives the primary server a second chance after the dirmngr is restarted.
KEYSERVER_CANDIDATES = (
    "hkps://keyserver.ubuntu.com",
    "hkps://keys.openpgp.org",
    "hkps://keyserver.ubuntu.com",
)


def configure_gpg_keyserver(gnupg_dir: Path, keyserver: str) -> None:
    """Write a bounded, HTTPS-only GnuPG keyserver configuration."""
    gnupg_dir.mkdir(parents=True, exist_ok=True)
    gnupg_dir.chmod(0o700)

    write_file(
        gnupg_dir / "gpg.conf",
        "\n".join(
            (
                "no-greeting",
                "no-permission-warning",
                f"keyserver {keyserver}",
                "keyserver-options timeout=30",
                "keyserver-options import-clean",
                "keyserver-options no-self-sigs-only",
                "",
            )
        ),
        mode=0o600,
    )
    write_file(
        gnupg_dir / "dirmngr.conf",
        "\n".join(
            (
                f"keyserver {keyserver}",
                "disable-ipv6",
                "connect-timeout 15",
                "connect-quick-timeout 10",
                "resolver-timeout 15",
                "",
            )
        ),
        mode=0o600,
    )
