from util.shell import build_path, chroot, copy_project_file, enable_unit


def setup_nvidia_ac_power() -> None:
    """Install the service that sets NVIDIA runtime power policy from AC state."""
    for name, target, mode in (
        ("nvidia-ac-power.py", "/usr/local/libexec/legion-nvidia-ac-power", 0o755),
        ("99-nvidia-ac-power.rules", "/etc/udev/rules.d/99-nvidia-ac-power.rules", 0o644),
        ("legion-nvidia-ac-power.service", "/etc/systemd/system/legion-nvidia-ac-power.service", 0o644),
    ):
        copy_project_file(f"config/host/legion/{name}", build_path(target), mode=mode)
    enable_unit(
        build_path("/etc/systemd/system"),
        "multi-user.target",
        "legion-nvidia-ac-power.service",
    )


def setup_dynamic_boost() -> None:
    """Run nvidia-powerd, NVIDIA's Dynamic Boost: without it the RTX 5070 Ti
    stays at its 70 W base limit whatever the platform profile; with it the
    profile decides (up to 140 W in max-power). Idle, it changes nothing."""
    chroot("systemctl enable nvidia-powerd.service")


def let_user_set_power_mode() -> None:
    """Let max write the platform profile (llm.py's max-power while serving)."""
    copy_project_file("config/host/legion/platform-profile.conf",
                      build_path("/etc/tmpfiles.d/x86-64-setup-platform-profile.conf"), mode=0o644)
