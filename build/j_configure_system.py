import json
import uuid

from util.login_password import MAIN_CHECKOUT
from util.shell import (
    PROJECT_ROOT,
    HostName,
    build_path,
    chroot,
    copy_project_file,
    read_project_file,
    remove_path,
    run_cmd,
    write_file,
)


def j_configure_system(
    hostname: HostName,
    username: str,
    machine_state: list[str],
    legtop_link: dict[str, str] | None,
) -> None:
    """Configure system hostname, locale, and timezone."""
    _set_hostname(hostname)
    _set_locale()
    _set_timezone()
    _install_timezone_follower()
    _distrust_emudhra()
    _configure_persistent_journal()
    _install_failed_boot_command()
    _install_windows_restart()
    _install_persist_snapshots()
    _install_hard_drive_upkeep()
    _install_machine_state(hostname, username, machine_state)
    _install_legtop_link(hostname, legtop_link)
    _install_firewall(hostname, legtop_link)
    _disable_llmnr()


def _install_machine_state(hostname: HostName, username: str, paths: list[str]) -> None:
    """Keep the machine's own state in private/secrets/ and put it back after a reinstall.

    config/setup/machine_state/machine_state.py says how; on 2026-12-01 a wiped
    /persist lost it all, and it was set up again by hand.
    """
    home = f"/home/{username}"
    items = [home + path[1:] if path.startswith("~/") else path for path in paths]
    listing = {"host": hostname, "secrets": str(MAIN_CHECKOUT / "private/secrets"), "items": items}
    write_file(build_path("/etc/x86-64-setup/machine-state"), json.dumps(listing, indent=1) + "\n")
    copy_project_file(
        "config/setup/machine_state/machine_state.py",
        build_path("/usr/local/bin/x86-64-setup-machine-state"),
        mode=0o755,
    )
    for unit in (
        "x86-64-setup-machine-state-restore.service",
        "x86-64-setup-machine-state-save.service",
        "x86-64-setup-machine-state-save.path",
    ):
        copy_project_file(f"config/setup/machine_state/{unit}", build_path(f"/etc/systemd/system/{unit}"))
    # Saved when one of them changes: the path unit watches each (a missing one through its nearest folder)
    write_file(
        build_path("/etc/systemd/system/x86-64-setup-machine-state-save.path.d/items.conf"),
        "[Path]\n" + "".join(f"PathChanged={item}\n" for item in items),
    )
    chroot("systemctl enable x86-64-setup-machine-state-restore.service x86-64-setup-machine-state-save.path")


def _install_legtop_link(hostname: HostName, link: dict[str, str] | None) -> None:
    """The Ethernet cable between the desktop and the legion (config/app/LLM Serve), as
    a NetworkManager connection: written into its persisted folder, so it was
    lost with /persist on 2026-12-01 when it was made by hand."""
    folder = build_path("/etc/NetworkManager/system-connections")
    path = folder / "legtop.nmconnection"
    # Its file until 2026-12-30: the same UUID as this one, and the folder is persisted, so it stays unless removed
    remove_path(folder / "llm-direct.nmconnection")
    if link is None:
        return
    # The same UUID at every build: NetworkManager sees one connection, changed (its seed is the
    # connection's name until 2026-12-30, llm-direct: kept, so the renamed one stays the same)
    connection_uuid = uuid.uuid5(uuid.NAMESPACE_DNS, f"llm-direct.{hostname}")
    template = read_project_file("config/system/legtop_link/legtop.nmconnection")
    write_file(
        path,
        template.format(uuid=connection_uuid, interface=link["interface"], address=link["address"]),
        mode=0o600,
    )
    # Its ports sometimes agree on 100 Mb/s after a suspend: taken down and up again, they agree on 2.5 Gb/s
    copy_project_file(
        "config/system/legtop_link/link_speed.py",
        build_path("/usr/local/bin/x86-64-setup-direct-link-speed"),
        mode=0o755,
    )
    unit = "x86-64-setup-direct-link-speed@.service"
    copy_project_file(f"config/system/legtop_link/{unit}", build_path(f"/etc/systemd/system/{unit}"))
    chroot(f"systemctl enable x86-64-setup-direct-link-speed@{link['interface']}.service")


def _install_firewall(hostname: HostName, link: dict[str, str] | None) -> None:
    """Let nothing in unasked but what config/system/firewall/firewall.nft
    allows, the host's own rules (config/host/<host>/firewall.nft) and the
    direct link's cable: until 2026-12-18 every listening port was open to any
    network a machine joined, a café's included."""
    ruleset = read_project_file("config/system/firewall/firewall.nft")
    host_rules = PROJECT_ROOT / f"config/host/{hostname}/firewall.nft"
    if host_rules.exists():
        ruleset += "\n" + host_rules.read_text()
    if link is not None:
        ruleset += (
            "\n# The direct link's cable (config/system/legtop_link): only the other machine\n"
            f'table inet x86_64_setup {{\n    chain host_input {{\n        iifname "{link["interface"]}" accept\n    }}\n}}\n'
        )
    write_file(build_path("/etc/x86-64-setup/firewall.nft"), ruleset)
    copy_project_file(
        "config/system/firewall/x86-64-setup-firewall.service",
        build_path("/etc/systemd/system/x86-64-setup-firewall.service"),
    )
    chroot("systemctl enable x86-64-setup-firewall.service")


def _disable_llmnr() -> None:
    """No LLMNR: anyone on the same network could answer a name lookup with
    their own address. The machines find each other through the tailnet."""
    write_file(
        build_path("/etc/systemd/resolved.conf.d/10-x86-64-setup-no-llmnr.conf"),
        "[Resolve]\nLLMNR=no\n",
    )


def _set_hostname(hostname: HostName) -> None:
    """Set the system hostname."""
    write_file(build_path("/etc/hostname"), hostname + "\n")


def _set_locale() -> None:
    """Configure system locale to en_CA.UTF-8."""
    locale_gen = build_path("/etc/locale.gen")
    # Uncomment en_CA.UTF-8 in locale.gen
    run_cmd(f"sed -i 's/^#en_CA.UTF-8/en_CA.UTF-8/' {locale_gen}")
    # Generate locales
    chroot("locale-gen")
    # Set system locale
    write_file(build_path("/etc/locale.conf"), "LANG=en_CA.UTF-8\n")


def _set_timezone() -> None:
    """The image's time zone, America/Toronto, until the machine says where it is
    (_install_timezone_follower()), and the hardware clock in local time.

    The hardware clock keeps local time, as Windows writes it (it boots on any of the machines from
    the USB SSD): one kept in UTC started Linux hours off after each Windows session, until the
    network's time came. /etc/adjtime says so (LOCAL), which systemd reads at boot. The build never
    writes the clock itself: in the image's zone, it would be wrong wherever the machine is in another.
    """
    localtime = build_path("/etc/localtime")
    run_cmd(f"ln -sf /usr/share/zoneinfo/America/Toronto {localtime}")
    write_file(build_path("/etc/adjtime"), "0.0 0 0.0\n0\nLOCAL\n")


def _distrust_emudhra() -> None:
    """eMudhra's authorities (emSign) are no longer trusted (config/system/certificates/)."""
    script = "/usr/local/lib/x86-64-setup/distrust-emudhra"
    copy_project_file("config/system/certificates/x86-64-setup-distrust-emudhra", build_path(script), mode=0o755)
    chroot(script)


def _install_timezone_follower() -> None:
    """The time zone follows the machine: the country its Wi-Fi access points say (their beacons), in a
    country of several zones where GeoClue places it, else the user's pick; each time a network is joined
    (a NetworkManager dispatcher script), kept across reboots and set again early at boot
    (config/system/timezone/)."""
    source = "config/system/timezone"
    copy_project_file(f"{source}/x86-64-setup-timezone", build_path("/usr/local/bin/x86-64-setup-timezone"),
                      mode=0o755)
    copy_project_file(f"{source}/x86-64-setup-timezone.conf",
                      build_path("/etc/geoclue/conf.d/90-x86-64-setup-timezone.conf"))
    copy_project_file(f"{source}/90-x86-64-setup-timezone",
                      build_path("/etc/NetworkManager/dispatcher.d/90-x86-64-setup-timezone"), mode=0o755)
    for unit in ("x86-64-setup-timezone.service", "x86-64-setup-timezone-restore.service"):
        copy_project_file(f"{source}/{unit}", build_path(f"/etc/systemd/system/{unit}"))
    chroot("systemctl enable x86-64-setup-timezone-restore.service")


def _install_failed_boot_command() -> None:
    """Install the command that gathers the evidence of a failed boot.

    It is used from the "Arch (previous build)" boot entry (doc/BOOT_SAFETY.md).
    """
    copy_project_file(
        "config/system/boot/x86-64-setup-failed-boot",
        build_path("/usr/local/bin/x86-64-setup-failed-boot"),
        mode=0o755,
    )


def _install_windows_restart() -> None:
    """"Restart into Windows" in the menu while a disk with Windows is plugged in.

    systemd-boot lists Windows only from its own EFI system partition; a plugged-in
    disk's Windows is started by the firmware, once (config/system/boot/x86-64-setup-windows-boot).
    """
    source = "config/system/boot"
    for command in ("x86-64-setup-windows-boot", "x86-64-setup-restart-into"):
        copy_project_file(f"{source}/{command}", build_path(f"/usr/local/bin/{command}"), mode=0o755)
    copy_project_file(
        f"{source}/restart-into-windows.desktop",
        build_path("/usr/local/share/x86-64-setup/restart-into-windows.desktop"),
    )
    copy_project_file(f"{source}/windows.svg", build_path("/usr/local/share/x86-64-setup/windows.svg"))
    copy_project_file(
        f"{source}/70-x86-64-setup-windows-disk.rules",
        build_path("/etc/udev/rules.d/70-x86-64-setup-windows-disk.rules"),
    )
    unit = "x86-64-setup-windows-menu.service"
    copy_project_file(f"{source}/{unit}", build_path(f"/etc/systemd/system/{unit}"))
    chroot(f"systemctl enable {unit}")


def _configure_persistent_journal() -> None:
    """Keep systemd journal entries across boots in the persisted journal path."""
    journal_conf = """[Journal]
Storage=persistent
RateLimitIntervalSec=0
MaxLevelStore=debug
SystemMaxUse=256M
SystemMaxFileSize=32M
"""
    write_file(
        build_path("/etc/systemd/journald.conf.d/10-persistent-boot-debug.conf"),
        journal_conf,
    )
    # Without a rate limit, one service repeating itself fills the 256M by
    # itself: systemd-resolved's "Using degraded feature set" for a DNS server
    # that comes and goes, 200,000 lines an hour, pushed out the hours before.
    # The other services' limit stays off; its own is 20 lines a minute (journald
    # raises that up to 6 times with much free disk space): it says each change once.
    write_file(
        build_path("/etc/systemd/system/systemd-resolved.service.d/10-log-rate-limit.conf"),
        "[Service]\nLogRateLimitIntervalSec=1min\nLogRateLimitBurst=20\n",
    )

    # /var/log/journal is bind-mounted from @persist by our local-fs service.
    # Make the native journal flush wait for that bind mount so early boot
    # messages are moved out of /run/log/journal and survive the next reboot.
    # Because systemd-journal-flush.service has DefaultDependencies=no, it is
    # otherwise not stopped during a normal shutdown. Its ExecStop must run
    # before umount.target so journald relinquishes the persistent journal
    # files before the bind mount is unmounted.
    flush_dropin = """[Unit]
Requires=mount-persisting-dirs.service
After=mount-persisting-dirs.service
Before=umount.target
Conflicts=umount.target
"""
    write_file(
        build_path(
            "/etc/systemd/system/systemd-journal-flush.service.d/10-persisting-journal.conf"
        ),
        flush_dropin,
    )


def _install_hard_drive_upkeep() -> None:
    """Each night, the hard drives (any ext4 one under ~/mnt on a spinning disk) get their files in pieces
    back in one and their scattered items rewritten side by side (config/system/hard_drive_upkeep/).
    Every machine: the USB HDD goes from one to another; with none mounted, it does nothing."""
    copy_project_file(
        "config/system/hard_drive_upkeep/hard_drive_upkeep.py",
        build_path("/usr/local/bin/x86-64-setup-hard-drive-upkeep"),
        mode=0o755,
    )
    for unit in ("x86-64-setup-hard-drive-upkeep.service", "x86-64-setup-hard-drive-upkeep.timer"):
        copy_project_file(f"config/system/hard_drive_upkeep/{unit}", build_path(f"/etc/systemd/system/{unit}"))
    chroot("systemctl enable x86-64-setup-hard-drive-upkeep.timer")


def _install_persist_snapshots() -> None:
    """Snapshot @persist every hour, kept 48 hours, out of reach of /persist.

    /persist has no other copy (on 2026-12-01 a build's cleanup erased it).
    """
    copy_project_file(
        "config/setup/persist_snapshot/x86-64-setup-persist-snapshot",
        build_path("/usr/local/bin/x86-64-setup-persist-snapshot"),
        mode=0o755,
    )
    for unit in ("x86-64-setup-persist-snapshot.service", "x86-64-setup-persist-snapshot.timer"):
        copy_project_file(f"config/setup/persist_snapshot/{unit}", build_path(f"/etc/systemd/system/{unit}"))
    chroot("systemctl enable x86-64-setup-persist-snapshot.timer")
