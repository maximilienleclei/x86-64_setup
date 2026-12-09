"""Legion's log of the Sony TV's connection (config/host/legion/tv_watch.py): read it with
journalctl --user -t x86-64-setup-tv-watch."""

from util.shell import build_path, copy_project_file

UNIT = "x86-64-setup-tv-watch.service"


def setup_tv_watch() -> None:
    """Install the watcher and start it with every Plasma session."""
    copy_project_file("config/host/legion/tv_watch.py", build_path("/usr/local/bin/x86-64-setup-tv-watch"), mode=0o755)
    copy_project_file(f"config/host/legion/{UNIT}", build_path(f"/etc/systemd/user/{UNIT}"))
    link = build_path(f"/etc/systemd/user/plasma-workspace.target.wants/{UNIT}")
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(f"/etc/systemd/user/{UNIT}")
