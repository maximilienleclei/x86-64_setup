from util.shell import build_path, user_home, write_file


def _setup_dropbox_autostart(
    username: str,
    *,
    build_path_fn=build_path,
    user_home_fn=user_home,
    write_file_fn=write_file,
) -> None:
    """Enable Dropbox without placing startup files in the user's home."""
    home = user_home_fn(username)

    # Dropbox may recreate this desktop file when it starts. With HOME pointed
    # at app/Dropbox, any new copy is outside the real home, but remove the
    # legacy copy from previous setups now.
    autostart_path = home / ".config/autostart/dropbox.desktop"
    if autostart_path.exists() or autostart_path.is_symlink():
        autostart_path.unlink()

    # Remove the per-user enablement written by the old setup. The service
    # itself is installed and enabled globally below, so no Dropbox-named
    # entry is needed below /home/{username}.
    user_wants_path = home / (
        ".config/systemd/user/default.target.wants/dropbox.service"
    )
    if user_wants_path.exists() or user_wants_path.is_symlink():
        user_wants_path.unlink()

    _setup_dropbox_browser_handler(
        username,
        user_home_fn=user_home_fn,
        write_file_fn=write_file_fn,
    )

    service_content = f"""[Unit]
Description=Dropbox
After=graphical-session.target
PartOf=graphical-session.target

[Service]
Type=simple
Environment=HOME=/home/{username}/app/Dropbox
Environment=XDG_CONFIG_HOME=/home/{username}/app/Dropbox/.config
Environment=XDG_DATA_HOME=/home/{username}/app/Dropbox/.local/share
Environment=XDG_CACHE_HOME=/home/{username}/app/Dropbox/.cache
Environment=XDG_STATE_HOME=/home/{username}/app/Dropbox/.local/state
Environment=XDG_CURRENT_DESKTOP=X-Generic
Environment=BROWSER=/usr/local/bin/arch-setup-dropbox-browser
ExecStart=/usr/local/bin/dropbox
ExecReload=/bin/kill -HUP $MAINPID
KillMode=control-group
Restart=on-failure
RestartSec=5

[Install]
WantedBy=graphical-session.target
"""
    service_path = build_path_fn("/etc/systemd/user/dropbox.service")
    write_file_fn(service_path, service_content)

    # systemctl --user cannot be used in the build chroot. A global user-unit
    # enablement starts this service with the graphical session's imported
    # DISPLAY/WAYLAND_DISPLAY environment, without creating a per-user
    # enablement link.
    wants_dir = build_path_fn("/etc/systemd/user/graphical-session.target.wants")
    wants_dir.mkdir(parents=True, exist_ok=True)
    symlink_path = wants_dir / "dropbox.service"
    if symlink_path.exists() or symlink_path.is_symlink():
        symlink_path.unlink()
    symlink_path.symlink_to("../dropbox.service")

    # Older images started Dropbox from default.target, before the graphical
    # session had imported its display environment. Remove that early-start
    # link when updating an existing installation.
    legacy_symlink_path = build_path_fn(
        "/etc/systemd/user/default.target.wants/dropbox.service"
    )
    if legacy_symlink_path.exists() or legacy_symlink_path.is_symlink():
        legacy_symlink_path.unlink()


def _setup_dropbox_browser_handler(
    username: str,
    *,
    user_home_fn=user_home,
    write_file_fn=write_file,
) -> None:
    """Give Dropbox's private HOME its own Brave URL association."""
    dropbox_home = user_home_fn(username) / "app/Dropbox"
    desktop_path = dropbox_home / ".local/share/applications/dropbox-brave.desktop"
    desktop_content = """[Desktop Entry]
Type=Application
Name=Brave
Exec=/usr/local/bin/arch-setup-dropbox-browser %U
Terminal=false
MimeType=text/html;text/xml;application/xhtml+xml;x-scheme-handler/http;x-scheme-handler/https;
"""
    write_file_fn(desktop_path, desktop_content)

    mimeapps_path = dropbox_home / ".config/mimeapps.list"
    defaults = {
        "application/xhtml+xml": "dropbox-brave.desktop",
        "text/html": "dropbox-brave.desktop",
        "text/xml": "dropbox-brave.desktop",
        "x-scheme-handler/http": "dropbox-brave.desktop",
        "x-scheme-handler/https": "dropbox-brave.desktop",
    }
    existing = mimeapps_path.read_text() if mimeapps_path.exists() else ""
    lines = existing.splitlines()
    section_start = next(
        (
            index
            for index, line in enumerate(lines)
            if line.strip().lower() == "[default applications]"
        ),
        None,
    )
    if section_start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append("[Default Applications]")
        lines.extend(
            f"{mime_type}={desktop_id}"
            for mime_type, desktop_id in defaults.items()
        )
    else:
        section_end = next(
            (
                index
                for index in range(section_start + 1, len(lines))
                if lines[index].strip().startswith("[")
            ),
            len(lines),
        )
        section_lines = lines[section_start + 1 : section_end]
        seen: set[str] = set()
        updated_section: list[str] = []
        for line in section_lines:
            key = line.split("=", 1)[0].strip() if "=" in line else ""
            if key not in defaults:
                updated_section.append(line)
                continue
            if key in seen:
                continue
            updated_section.append(f"{key}={defaults[key]}")
            seen.add(key)
        updated_section.extend(
            f"{mime_type}={desktop_id}"
            for mime_type, desktop_id in defaults.items()
            if mime_type not in seen
        )
        lines = lines[: section_start + 1] + updated_section + lines[section_end:]

    write_file_fn(mimeapps_path, "\n".join(lines).rstrip() + "\n")
