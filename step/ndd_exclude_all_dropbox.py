from util.shell import build_path, copy_project_file, enable_unit

_UNIT = "x86-64-setup-dropbox-exclude-all.service"


def setup_dropbox_exclude_all() -> None:
    """Keep every Dropbox file online only (host choice in step/n_setup_apps.py).

    A user service adds each top-level entry of the Dropbox folder to the
    daemon's selective-sync ignore set (config/dropbox/dropbox_exclude_all.py).
    """
    copy_project_file(
        "config/dropbox/dropbox_exclude_all.py",
        build_path("/usr/local/bin/x86-64-setup-dropbox-exclude-all"),
        mode=0o755,
    )
    copy_project_file(
        f"config/dropbox/{_UNIT}", build_path(f"/etc/systemd/user/{_UNIT}")
    )
    enable_unit(build_path("/etc/systemd/user"), "graphical-session.target", _UNIT)
