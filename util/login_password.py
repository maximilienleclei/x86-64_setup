"""The user's login password hash, kept out of the repository.

``update`` reuses the hash of the running system (``/etc/shadow``), so a
password changed with ``passwd`` survives the next rebuild. ``install`` (or an
update on a system without a usable hash) asks for the password and hashes it
with yescrypt through the system's libxcrypt.
"""

import ctypes
import ctypes.util
import getpass
from pathlib import Path

SHADOW_PATH = Path("/etc/shadow")


def login_password_hash(mode: str, username: str) -> str:
    """Return the crypt(3) hash to give ``username`` in the new system."""
    if mode == "update":
        existing = read_shadow_hash(username)
        if existing:
            return existing
        print(f"No usable password hash for {username} in {SHADOW_PATH}.")
    return hash_password(prompt_password(username))


def read_shadow_hash(username: str) -> str | None:
    """Return the hash of ``username`` in ``SHADOW_PATH``, or None.

    Locked or empty entries (``!``, ``*``, ``""``) count as missing.
    """
    try:
        lines = SHADOW_PATH.read_text().splitlines()
    except FileNotFoundError:
        return None
    for line in lines:
        fields = line.split(":")
        if len(fields) > 1 and fields[0] == username:
            password_hash = fields[1]
            if password_hash.startswith("$"):
                return password_hash
            return None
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
