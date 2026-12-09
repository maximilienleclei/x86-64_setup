"""Change the login and disk password of every machine at once.

    sudo python change_password.py          # set a new password
    sudo python change_password.py setup    # once per machine, after a reboot

A new password goes to ``private/secrets/`` (git-ignored, synced by Proton Drive): its hash
for the login, and the password itself encrypted for each set-up machine for
the disk. The login password changes here right away; ``sudo python build.py
update`` then gives the disk and the new image the new password together, on
this machine and (after you confirm it) on the others. See "Change the password" in
doc/RECIPES.md.
"""

import getpass
import logging
import os
import subprocess
import sys

# This checkout is synced by Proton Drive: never write bytecode next to it.
sys.dont_write_bytecode = True

from config.hosts import HOSTS  # noqa: E402
from config.loader import load_config  # noqa: E402
from config.util import detect_hostname  # noqa: E402
from util import disk_password, login_password  # noqa: E402
from util.misc import get_partition  # noqa: E402

USERNAME = "max"


def change(host: str, device: str) -> None:
    """Set a new password here and publish it for the other machines."""
    if not disk_password.is_set_up():
        # Changing only the login password would split the two.
        sys.exit("Run 'sudo python change_password.py setup' on this machine first.")
    password = login_password.prompt_password(USERNAME)
    login_password.write_synced_hash(login_password.hash_password(password))
    hosts = disk_password.registered_hosts()
    disk_password.encrypt_password(password, hosts)
    disk_password.write_change_note(host)

    _apply_login_hash(login_password.read_synced_hash())
    print("Login password changed here. Now run 'sudo python build.py update':")
    print("it gives the disk and the new image the new password together.")

    others = [name for name in hosts if name != host]
    missing = [name for name in HOSTS if name not in hosts]
    if others:
        print(f"Their next 'build.py update' brings it to: {', '.join(others)}.")
    if missing:
        print(f"Not set up yet (login password only): {', '.join(missing)}.")


def setup(host: str, device: str) -> None:
    """Let this machine change its disk password on its own from now on."""
    if not _is_persisted(disk_password.STATE_DIR):
        sys.exit(
            f"{disk_password.STATE_DIR} is not persisted yet: run "
            "'sudo python build.py update', reboot, then run setup again."
        )
    disk_password.STATE_DIR.chmod(0o700)
    disk_password.create_machine_key(host)

    if not disk_password.disk_key_slot_file().is_file():
        for _ in range(3):
            current = getpass.getpass("Current disk password: ")
            try:
                disk_password.enroll_disk_key(device, current)
                break
            except disk_password.DiskPasswordError as error:
                print(f"Not accepted: {error}")
        else:
            sys.exit("Setup stopped; nothing was changed on the disk.")

    synced_hash = login_password.read_synced_hash()
    if not synced_hash:
        print("No synced password yet: run 'sudo python change_password.py'.")
        return
    readable = disk_password.decrypt_password(host)
    if readable is None or not login_password.verify_password(readable, synced_hash):
        # This machine joined after the last change: take the password once.
        while True:
            password = getpass.getpass("Your password (the one set with change_password.py): ")
            if login_password.verify_password(password, synced_hash):
                break
            print("That is not the synced password.")
        disk_password.encrypt_password(password, [host])

    _apply_login_hash(synced_hash)
    print("Setup done. Now run 'sudo python build.py update': it gives the disk")
    print("and the new image the synced password together.")


def _apply_login_hash(password_hash: str) -> None:
    """Give the running system this login hash (the next image has it too)."""
    subprocess.run(
        ["chpasswd", "--encrypted"],
        input=f"{USERNAME}:{password_hash}\n",
        text=True,
        check=True,
    )


def _is_persisted(path) -> bool:
    """Return whether ``path`` is a mount point (persisted directories are)."""
    with open("/proc/self/mountinfo") as mountinfo:
        return any(line.split()[4] == str(path) for line in mountinfo)


def main() -> int:
    if len(sys.argv) > 2 or sys.argv[1:] not in ([], ["setup"]):
        print(__doc__)
        return 1
    if os.geteuid() != 0:
        print("Run this with sudo.")
        return 1
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("util.shell").setLevel(logging.WARNING)
    host = detect_hostname()
    device = get_partition(load_config(host).main_disk, 2)
    if sys.argv[1:] == ["setup"]:
        setup(host, device)
    else:
        change(host, device)
    return 0


if __name__ == "__main__":
    sys.exit(main())
