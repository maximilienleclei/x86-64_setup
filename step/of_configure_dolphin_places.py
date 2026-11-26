import os
import subprocess
from pathlib import Path

from util.misc import get_partition
from util.shell import chroot, write_file, user_home

def setup_dolphin_places(
    username: str,
    main_disk: str,
    main_partition_name: str | None,
    show_nextcloud: bool,
) -> None:
    """Configure Dolphin's Places list and system-device visibility."""
    main_partition = get_partition(main_disk, 2)
    root_device = "/dev/mapper/root"
    xbel_content = _render_dolphin_places(
        username,
        show_nextcloud,
        main_partition_name is not None,
        _udisks_udi(main_partition),
        _device_uuid(main_partition),
        _udisks_udi(root_device),
        _device_uuid(root_device),
    )

    home = f"/home/{username}"
    places_path = user_home(username) / ".local/share/user-places.xbel"
    write_file(places_path, xbel_content)
    chroot(f"chown {username}:{username} {home}/.local/share/user-places.xbel")


def _render_dolphin_places(
    username: str,
    show_nextcloud: bool,
    show_main_partition: bool,
    main_partition_udi: str,
    main_partition_uuid: str,
    root_udi: str,
    root_uuid: str,
) -> str:
    """Render the XBEL state used for a host's Dolphin sidebar."""
    home = f"/home/{username}"
    bookmarks = _xbel_bookmark(
        "Home", f"file://{home}", "user-home", "default/0", True
    )
    bookmarks += _xbel_bookmark(
        "Downloads", f"file://{home}/Downloads", "folder-downloads", "default/3", True
    )

    if show_nextcloud:
        bookmarks += _xbel_bookmark(
            "Nextcloud",
            f"file://{home}/cloud/Nextcloud",
            "nextcloud-logo",
            "custom/1",
            False,
        )

    bookmarks += _xbel_bookmark(
        "Dropbox",
        f"file://{home}/cloud/Dropbox",
        "dropboxstatus-logo",
        "custom/0",
        False,
    )
    # The Nextcloud and Proton Drive icons are in home_file/all/.local/share/icons.
    bookmarks += _xbel_bookmark(
        "Proton Drive",
        f"file://{home}/cloud/Proton Drive",
        "proton-drive-logo",
        "custom/3",
        False,
    )
    bookmarks += _xbel_bookmark(
        "Trash",
        "trash:/",
        "user-trash",
        "custom/2",
        False,
    )

    bookmarks += _xbel_bookmark(
        "Recent Files",
        "recentlyused:/files",
        "document-open-recent",
        "recent-files",
        True,
        hidden=True,
    )
    bookmarks += _xbel_bookmark(
        "Recent Locations",
        "recentlyused:/locations",
        "folder-open-recent",
        "recent-locations",
        True,
        hidden=True,
    )

    bookmarks += _xbel_device_separator(
        main_partition_udi,
        main_partition_uuid,
        hidden=not show_main_partition,
    )
    bookmarks += _xbel_device_separator(
        root_udi,
        root_uuid,
        hidden=True,
    )

    xbel_content = f"""\
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE xbel>
<xbel xmlns:bookmark="http://www.freedesktop.org/standards/desktop-bookmarks" xmlns:kdepriv="http://www.kde.org/kdepriv" xmlns:mime="http://www.freedesktop.org/standards/shared-mime-info">
 <info>
  <metadata owner="http://www.kde.org">
   <kde_places_version>4</kde_places_version>
   <withRecentlyUsed>true</withRecentlyUsed>
   <GroupState-RecentlySaved-IsHidden>true</GroupState-RecentlySaved-IsHidden>
  </metadata>
 </info>
{bookmarks}</xbel>
"""
    return xbel_content


def _device_uuid(device: str) -> str:
    """Return the filesystem or partition UUID used by Dolphin's device record."""
    try:
        result = subprocess.run(
            ["blkid", "-s", "UUID", "-o", "value", device],
            capture_output=True,
            check=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        raise RuntimeError(f"Could not read UUID for {device}") from error

    uuid = result.stdout.strip()
    if not uuid:
        raise RuntimeError(f"No UUID found for {device}")
    return uuid


def _udisks_udi(device: str) -> str:
    """Return the UDisks object path for a block device node."""
    device_name = Path(os.path.realpath(device)).name
    escaped_name = "".join(
        character
        if character.isalnum() or character == "_"
        else f"_{ord(character):02x}"
        for character in device_name
    )
    return f"/org/freedesktop/UDisks2/block_devices/{escaped_name}"


def _xbel_device_separator(udi: str, uuid: str, hidden: bool) -> str:
    """Generate a Dolphin device record used to persist its hidden state."""
    hidden_str = "true" if hidden else "false"
    return f""" <separator>
  <info>
   <metadata owner="http://www.kde.org">
    <UDI>{udi}</UDI>
    <uuid>{uuid}</uuid>
    <isSystemItem>true</isSystemItem>
    <IsHidden>{hidden_str}</IsHidden>
   </metadata>
  </info>
 </separator>
"""


def _xbel_bookmark(
    title: str,
    href: str,
    icon: str,
    entry_id: str,
    is_system: bool,
    hidden: bool = False,
) -> str:
    """Generate a single XBEL bookmark entry."""
    system_str = "true" if is_system else "false"
    hidden_line = "\n    <IsHidden>true</IsHidden>" if hidden else ""
    return f""" <bookmark href="{href}">
  <title>{title}</title>
  <info>
   <metadata owner="http://freedesktop.org">
    <bookmark:icon name="{icon}"/>
   </metadata>
   <metadata owner="http://www.kde.org">
    <ID>{entry_id}</ID>
    <isSystemItem>{system_str}</isSystemItem>{hidden_line}
 </metadata>
 </info>
</bookmark>
"""
