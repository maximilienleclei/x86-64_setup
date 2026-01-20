from utils.shell import run_cmd, chroot, write_file, build_path, HostName


def j_configure_locale(hostname: HostName) -> None:
    """Configure system locale, timezone, and hostname."""
    _set_hostname(hostname)
    _set_locale()
    _set_timezone()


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
    """Set timezone to America/Toronto and sync hardware clock."""
    localtime = build_path("/etc/localtime")
    run_cmd(f"ln -sf /usr/share/zoneinfo/America/Toronto {localtime}")
    chroot("hwclock --systohc")
