"""The Deck's Steam button opens the Digital Play Interface (config/host/deck/steam_button.py): read its log with
journalctl --user -t x86-64-setup-steam-button."""

from util.shell import build_path, copy_project_file

UNIT = "x86-64-setup-steam-button.service"


def setup_steam_button() -> None:
    """Install the watcher and start it with every Plasma session."""
    copy_project_file(
        "config/host/deck/steam_button.py", build_path("/usr/local/bin/x86-64-setup-steam-button"), mode=0o755
    )
    copy_project_file(f"config/host/deck/{UNIT}", build_path(f"/etc/systemd/user/{UNIT}"))
    link = build_path(f"/etc/systemd/user/plasma-workspace.target.wants/{UNIT}")
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(f"/etc/systemd/user/{UNIT}")
