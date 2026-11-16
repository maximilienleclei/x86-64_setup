"""Change the login password on every machine.

Run as the user (not with sudo): ``python change_password.py``. The new hash
goes to ``secrets/login_password_hash`` (git-ignored, synced by Dropbox),
read by ``build.py`` on each machine, and is applied to this machine right
away. The other machines take it at
their next update.
"""

import os
import subprocess
import sys

# This checkout is synced by Dropbox: never write bytecode next to it.
sys.dont_write_bytecode = True

from util.login_password import (  # noqa: E402
    SYNCED_HASH_PATH,
    hash_password,
    prompt_password,
    write_synced_hash,
)

USERNAME = "max"


def main() -> int:
    if os.geteuid() == 0:
        print("Run this as your user, without sudo.")
        return 1
    password_hash = hash_password(prompt_password(USERNAME))
    write_synced_hash(password_hash)
    print(f"Saved the new hash in {SYNCED_HASH_PATH}")
    subprocess.run(
        ["sudo", "chpasswd", "--encrypted"],
        input=f"{USERNAME}:{password_hash}\n",
        text=True,
        check=True,
    )
    print("Applied on this machine. Other machines take it at their next update.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
