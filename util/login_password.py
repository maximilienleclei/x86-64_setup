"""The user's login password hash, kept out of git.

The hash lives in ``private/secrets/login_password_hash``, a git-ignored file of the
checkout: Proton Drive syncs it to every machine, ``flash_iso.sh`` copies it onto
the live USB, git never sees it (the repository is public).
``change_password.py`` writes it. A build reads it from its own checkout, then
from the main checkout (builds run from worktrees, which lack ignored files).
Without it, ``update`` keeps the running system's hash (``/etc/shadow``), and
otherwise the build asks for the password.
"""

import ctypes
import ctypes.util
import getpass
import logging
import os
import re
from pathlib import Path

logger = logging.getLogger(__name__)

SECRET_RELATIVE_PATH = Path("private/secrets/login_password_hash")
PROJECT_ROOT = Path(__file__).resolve().parent.parent
# Where the system finds the main checkout (Proton Drive's folder is the home)
MAIN_CHECKOUT = Path("/home/max/produce/x86-64_setup")
# Where it was while Proton Drive's folder was ~/cloud/Proton Drive: a machine keeps it
# there until it boots an image of today (config/setup/home_layout/home_layout.py moves it)
FORMER_MAIN_CHECKOUT = Path("/home/max/cloud/Proton Drive/produce/x86-64_setup")


def checkout_on_this_machine() -> Path:
    """The main checkout where it is on this machine now: what a build reads of it
    (private/secrets/). What the image says of it is MAIN_CHECKOUT, where it is once booted."""
    if MAIN_CHECKOUT.is_dir() or not FORMER_MAIN_CHECKOUT.is_dir():
        return MAIN_CHECKOUT
    return FORMER_MAIN_CHECKOUT


# Where change_password.py writes; build.py reads the first one that exists.
SYNCED_HASH_PATH = PROJECT_ROOT / SECRET_RELATIVE_PATH
SYNCED_HASH_PATHS = (SYNCED_HASH_PATH, checkout_on_this_machine() / SECRET_RELATIVE_PATH)
SHADOW_PATH = Path("/etc/shadow")

# crypt(3) output: "$id$...", base64-like characters only. Anything else
# (quotes, spaces, ":") is rejected: the hash ends up in a shell command.
_HASH = re.compile(r"\$[A-Za-z0-9./$=]+")


def is_valid_hash(text: str) -> bool:
    """Return whether ``text`` looks like a crypt(3) hash."""
    return _HASH.fullmatch(text) is not None


def login_password_hash(mode: str, username: str) -> str:
    """Return the crypt(3) hash to give ``username`` in the new system."""
    synced = read_synced_hash()
    if synced:
        return synced
    if mode == "update":
        current = read_shadow_hash(username)
        if current:
            return current
        print(f"No usable password hash for {username} in {SECRET_RELATIVE_PATH} or {SHADOW_PATH}.")
    return hash_password(prompt_password(username))


def install_password(username: str) -> tuple[str, str]:
    """Ask once for the password of a new install; return it and its hash.

    It becomes both the disk and the login password. With a synced hash (the
    ``private/secrets/`` copy on the live USB) the password must match it, which also
    catches typos; without one it is asked twice.
    """
    synced = read_synced_hash()
    if not synced:
        password = prompt_password(username)
        return password, hash_password(password)
    while True:
        password = getpass.getpass(f"Password for {username} (disk and login): ")
        if verify_password(password, synced):
            return password, synced
        print(f"That is not the password of {SECRET_RELATIVE_PATH}; try again.")


def read_synced_hash() -> str | None:
    """Return the first valid hash in ``SYNCED_HASH_PATHS``, or None."""
    for path in SYNCED_HASH_PATHS:
        try:
            text = path.read_text().strip()
        except (FileNotFoundError, PermissionError):
            continue  # Proton Drive is not synced here yet, or root may not read it
        if is_valid_hash(text):
            logger.info("Login password: hash from %s", path)
            return text
        logger.warning("Ignoring %s: not a password hash", path)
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
    # change_password.py runs as root: keep the files the checkout owner's.
    owner = SYNCED_HASH_PATH.parent.parent.stat()
    for path in (SYNCED_HASH_PATH.parent, SYNCED_HASH_PATH):
        os.chown(path, owner.st_uid, owner.st_gid)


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


def _libcrypt() -> ctypes.CDLL:
    libcrypt = ctypes.CDLL(ctypes.util.find_library("crypt") or "libcrypt.so.2")
    libcrypt.crypt_gensalt.restype = ctypes.c_char_p
    libcrypt.crypt_gensalt.argtypes = [
        ctypes.c_char_p, ctypes.c_ulong, ctypes.c_char_p, ctypes.c_int
    ]
    libcrypt.crypt.restype = ctypes.c_char_p
    libcrypt.crypt.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    return libcrypt


def hash_password(password: str) -> str:
    """Hash ``password`` with yescrypt (``$y$``), the Arch default."""
    libcrypt = _libcrypt()
    # Default cost, salt from the kernel's random source.
    setting = libcrypt.crypt_gensalt(b"$y$", 0, None, 0)
    if not setting:
        raise RuntimeError("libxcrypt could not generate a yescrypt salt")
    result = libcrypt.crypt(password.encode(), setting)
    if not result or not result.startswith(b"$y$"):
        raise RuntimeError("libxcrypt could not hash the password")
    return result.decode()


def verify_password(password: str, password_hash: str) -> bool:
    """Return whether ``password`` produces ``password_hash``."""
    result = _libcrypt().crypt(password.encode(), password_hash.encode())
    return result is not None and result.decode() == password_hash
