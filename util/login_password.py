"""The user's login password hash, kept out of the repository.

The hash is synced between the machines through Dropbox, in a file next to the
repository (never inside it: the repository is public). ``change_password.py``
writes that file. ``build.py update`` takes the hash from it, falling back to
the running system (``/etc/shadow``) and then to a prompt. ``build.py
install`` runs from the live USB, without Dropbox, so it asks.
"""

import ctypes
import ctypes.util
import getpass
import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

SYNCED_HASH_PATH = Path(
    "/home/max/cloud/Dropbox/produce/arch_setup_secrets/login_password_hash"
)
SHADOW_PATH = Path("/etc/shadow")

# crypt(3) output: "$id$...", base64-like characters only. Anything else
# (quotes, spaces, ":") is rejected: the hash ends up in a shell command.
_HASH = re.compile(r"\$[A-Za-z0-9./$=]+")


def is_valid_hash(text: str) -> bool:
    """Return whether ``text`` looks like a crypt(3) hash."""
    return _HASH.fullmatch(text) is not None


def login_password_hash(mode: str, username: str) -> str:
    """Return the crypt(3) hash to give ``username`` in the new system."""
    if mode == "update":
        synced = read_synced_hash()
        current = read_shadow_hash(username)
        if synced:
            if current and current != synced:
                logger.info("Login password: taking the new hash from %s", SYNCED_HASH_PATH)
            return synced
        if current:
            return current
        print(f"No usable password hash for {username} in {SYNCED_HASH_PATH} or {SHADOW_PATH}.")
    return hash_password(prompt_password(username))


def read_synced_hash() -> str | None:
    """Return the hash in ``SYNCED_HASH_PATH``, or None if absent or invalid."""
    try:
        text = SYNCED_HASH_PATH.read_text().strip()
    except FileNotFoundError:
        return None
    if is_valid_hash(text):
        return text
    logger.warning("Ignoring %s: not a password hash", SYNCED_HASH_PATH)
    return None


def write_synced_hash(password_hash: str) -> None:
    """Store ``password_hash`` in ``SYNCED_HASH_PATH`` (owner-only)."""
    if not is_valid_hash(password_hash):
        raise ValueError("not a password hash")
    SYNCED_HASH_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = SYNCED_HASH_PATH.with_name(SYNCED_HASH_PATH.name + ".new")
    temporary.touch(mode=0o600)
    temporary.write_text(password_hash + "\n")
    temporary.replace(SYNCED_HASH_PATH)


def read_shadow_hash(username: str) -> str | None:
    """Return the hash of ``username`` in ``SHADOW_PATH``, or None.

    Locked or empty entries (``!``, ``*``, ``""``) count as missing.
    """
    try:
        lines = SHADOW_PATH.read_text().splitlines()
    except (FileNotFoundError, PermissionError):
        return None
    for line in lines:
        fields = line.split(":")
        if len(fields) > 1 and fields[0] == username:
            return fields[1] if is_valid_hash(fields[1]) else None
    return None


def prompt_password(username: str) -> str:
    """Ask for the login password twice until both entries match."""
    while True:
        password = getpass.getpass(f"Login password for {username}: ")
        if not password:
            print("The password cannot be empty.")
            continue
        if getpass.getpass("Repeat the password: ") == password:
            return password
        print("The passwords do not match.")


def hash_password(password: str) -> str:
    """Hash ``password`` with yescrypt (``$y$``), the Arch default."""
    libcrypt = ctypes.CDLL(ctypes.util.find_library("crypt") or "libcrypt.so.2")
    libcrypt.crypt_gensalt.restype = ctypes.c_char_p
    libcrypt.crypt_gensalt.argtypes = [
        ctypes.c_char_p, ctypes.c_ulong, ctypes.c_char_p, ctypes.c_int
    ]
    libcrypt.crypt.restype = ctypes.c_char_p
    libcrypt.crypt.argtypes = [ctypes.c_char_p, ctypes.c_char_p]

    # Default cost, salt from the kernel's random source.
    setting = libcrypt.crypt_gensalt(b"$y$", 0, None, 0)
    if not setting:
        raise RuntimeError("libxcrypt could not generate a yescrypt salt")
    result = libcrypt.crypt(password.encode(), setting)
    if not result or not result.startswith(b"$y$"):
        raise RuntimeError("libxcrypt could not hash the password")
    return result.decode()
