"""A left and a right Joy-Con one controller in games, as in the Digital Play Interface
(config/system/controllers/joycon_pairs.py): read its log with journalctl -u x86-64-setup-joycon-pairs."""

from util.shell import build_path, chroot, copy_project_file

UNIT = "x86-64-setup-joycon-pairs.service"


def setup_joycon_pairs() -> None:
    """Install the service and start it at boot."""
    copy_project_file(
        "config/system/controllers/joycon_pairs.py", build_path("/usr/local/bin/x86-64-setup-joycon-pairs"), mode=0o755
    )
    copy_project_file(f"config/system/controllers/{UNIT}", build_path(f"/etc/systemd/system/{UNIT}"), mode=0o644)
    chroot(f"systemctl enable {UNIT}")
