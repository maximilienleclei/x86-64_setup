from util.shell import build_path, write_file


def _setup_laptop_logind() -> None:
    """Configure logind to suspend when a laptop lid closes or power is pressed."""
    _write_laptop_logind("suspend")


def _setup_macbook_logind() -> None:
    """Configure the MacBook to shut down instead of using broken suspend."""
    _write_laptop_logind("poweroff")


def _write_laptop_logind(action: str) -> None:
    logind_dir = build_path("/etc/systemd/logind.conf.d")
    logind_dir.mkdir(parents=True, exist_ok=True)
    write_file(logind_dir / "no-sleep.conf", f"""[Login]
HandlePowerKey={action}
HandleSuspendKey={action}
HandleLidSwitch={action}
HandleLidSwitchExternalPower={action}
HandleLidSwitchDocked={action}
IdleAction=ignore
""")


def _setup_power_button_logind() -> None:
    """Configure systemd-logind power button to suspend instead of power off."""
    logind_dir = build_path("/etc/systemd/logind.conf.d")
    logind_dir.mkdir(parents=True, exist_ok=True)
    write_file(logind_dir / "power-button.conf", """[Login]
HandlePowerKey=suspend
""")
