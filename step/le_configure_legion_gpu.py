from util.shell import build_path, copy_project_file, enable_unit


def setup_nvidia_ac_power() -> None:
    """Install the service that sets NVIDIA runtime power policy from AC state."""
    for name, target, mode in (
        ("nvidia-ac-power.py", "/usr/local/libexec/legion-nvidia-ac-power", 0o755),
        ("99-nvidia-ac-power.rules", "/etc/udev/rules.d/99-nvidia-ac-power.rules", 0o644),
        ("legion-nvidia-ac-power.service", "/etc/systemd/system/legion-nvidia-ac-power.service", 0o644),
    ):
        copy_project_file(f"config/legion/{name}", build_path(target), mode=mode)
    enable_unit(
        build_path("/etc/systemd/system"),
        "multi-user.target",
        "legion-nvidia-ac-power.service",
    )
