from pathlib import Path

from util.shell import build_path, write_file


def setup_nvidia_ac_power() -> None:
    source = Path(__file__).resolve().parents[1] / 'config/legion'
    for name, target, mode in (
        ('nvidia-ac-power.py', '/usr/local/libexec/legion-nvidia-ac-power', 0o755),
        ('99-nvidia-ac-power.rules', '/etc/udev/rules.d/99-nvidia-ac-power.rules', 0o644),
        ('legion-nvidia-ac-power.service', '/etc/systemd/system/legion-nvidia-ac-power.service', 0o644),
    ):
        write_file(build_path(target), (source / name).read_text(), mode=mode)
    link = build_path('/etc/systemd/system/multi-user.target.wants/legion-nvidia-ac-power.service')
    link.parent.mkdir(parents=True, exist_ok=True)
    if not link.is_symlink():
        link.symlink_to('../legion-nvidia-ac-power.service')
