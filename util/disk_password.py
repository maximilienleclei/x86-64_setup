"""Keep each machine's disk (LUKS) password equal to the synced login password.

A hash cannot give back a password, so ``change_password.py`` also stores the
password itself in ``secrets/disk_password/<host>.enc``, encrypted (RSA-OAEP)
for each machine's own key. ``build.py update`` decrypts this machine's copy
and, if the disk does not accept it yet, swaps it in.

To change a disk password, cryptsetup needs a key that already works. Each
machine gets one once (``sudo python change_password.py setup``): a random
key file in a LUKS key slot of its own. It lives with the machine's private
key in ``STATE_DIR``, a root-only persisted directory inside the encrypted
disk.

Order of a change, so that a failure never leaves the disk without a working
password: back up the header, add the new password, check it, and only then
remove the old password slots. The key-file slot is never removed.
"""

import json
import logging
import os
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from util import login_password

logger = logging.getLogger(__name__)

STATE_DIR = Path("/var/lib/arch-setup-disk-password")
SECRETS_DIR = login_password.SYNCED_HASH_PATH.parent
HEADER_BACKUPS_KEPT = 3


class DiskPasswordError(RuntimeError):
    """The disk password could not be checked or changed."""


# --- Paths -----------------------------------------------------------------

def machine_private_key() -> Path:
    return STATE_DIR / "machine_key.pem"


def disk_key_file() -> Path:
    return STATE_DIR / "disk_key"


def disk_key_slot_file() -> Path:
    return STATE_DIR / "disk_key.slot"


def public_key_path(host: str) -> Path:
    return SECRETS_DIR / "machine_keys" / f"{host}.pem"


def encrypted_password_path(host: str) -> Path:
    return SECRETS_DIR / "disk_password" / f"{host}.enc"


def registered_hosts() -> list[str]:
    """Return the machines that registered a public key, sorted."""
    return sorted(path.stem for path in (SECRETS_DIR / "machine_keys").glob("*.pem"))


def is_set_up() -> bool:
    return disk_key_file().is_file() and machine_private_key().is_file()


# --- Commands --------------------------------------------------------------

def _run(args: list[str], stdin: bytes | None = None) -> subprocess.CompletedProcess:
    """Run a command without a shell; secrets only ever travel on stdin."""
    return subprocess.run(args, input=stdin, capture_output=True, check=False)


def _check(args: list[str], stdin: bytes | None = None) -> bytes:
    result = _run(args, stdin)
    if result.returncode != 0:
        message = result.stderr.decode(errors="replace").strip()
        raise DiskPasswordError(f"{args[0]} {args[1]} failed: {message}")
    return result.stdout


# --- Encryption of the password for each machine ---------------------------

def create_machine_key(host: str) -> None:
    """Create this machine's key pair (once) and publish its public key."""
    private_key = machine_private_key()
    if not private_key.is_file():
        old_umask = os.umask(0o077)
        try:
            _check(["openssl", "genpkey", "-algorithm", "RSA",
                    "-pkeyopt", "rsa_keygen_bits:4096", "-out", str(private_key)])
        finally:
            os.umask(old_umask)
    public_pem = _check(["openssl", "pkey", "-in", str(private_key), "-pubout"])
    _write_synced(public_key_path(host), public_pem)


def encrypt_password(password: str, hosts: list[str]) -> None:
    """Store ``password`` encrypted for each machine in ``hosts``."""
    for host in hosts:
        ciphertext = _check(
            ["openssl", "pkeyutl", "-encrypt", "-pubin",
             "-inkey", str(public_key_path(host)),
             "-pkeyopt", "rsa_padding_mode:oaep", "-pkeyopt", "rsa_oaep_md:sha256"],
            password.encode(),
        )
        _write_synced(encrypted_password_path(host), ciphertext)


def decrypt_password(host: str) -> str | None:
    """Return this machine's copy of the password, or None if unreadable."""
    path = encrypted_password_path(host)
    if not path.is_file() or not machine_private_key().is_file():
        return None
    result = _run(
        ["openssl", "pkeyutl", "-decrypt", "-inkey", str(machine_private_key()),
         "-pkeyopt", "rsa_padding_mode:oaep", "-pkeyopt", "rsa_oaep_md:sha256",
         "-in", str(path)],
    )
    if result.returncode != 0:
        return None
    return result.stdout.decode()


def _write_synced(path: Path, content: bytes) -> None:
    """Write a file under ``secrets/``, owned by the checkout's owner."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".new")
    temporary.touch(mode=0o600)
    temporary.write_bytes(content)
    temporary.replace(path)
    owner = SECRETS_DIR.parent.stat()
    for item in (SECRETS_DIR, path.parent, path):
        os.chown(item, owner.st_uid, owner.st_gid)


# --- LUKS ------------------------------------------------------------------

def active_slots(device: str) -> set[int]:
    """Return the numbers of the key slots in use on ``device``."""
    metadata = json.loads(_check(["cryptsetup", "luksDump", "--dump-json-metadata", device]))
    return {int(slot) for slot in metadata["keyslots"]}


def accepts(device: str, password: str, slot: int | None = None) -> bool:
    """Return whether ``device`` opens with ``password`` (nothing is mapped)."""
    args = ["cryptsetup", "open", "--test-passphrase", "--key-file", "-", device]
    if slot is not None:
        args[3:3] = ["--key-slot", str(slot)]
    return _run(args, password.encode()).returncode == 0


def _with_key_file(content: bytes, action) -> None:
    """Call ``action(path)`` with ``content`` in a root-only file in RAM."""
    descriptor, name = tempfile.mkstemp(dir="/run")
    try:
        os.write(descriptor, content)
        os.close(descriptor)
        action(name)
    finally:
        os.unlink(name)


def enroll_disk_key(device: str, current_password: str) -> None:
    """Add this machine's key-file slot, authorized by the current password."""
    if not accepts(device, current_password):
        raise DiskPasswordError("the disk does not accept this password")
    key_file = disk_key_file()
    if not key_file.is_file():
        old_umask = os.umask(0o077)
        try:
            key_file.write_bytes(os.urandom(64))
        finally:
            os.umask(old_umask)
    before = active_slots(device)
    # The key is random (512 bits): a slow key derivation adds nothing.
    _with_key_file(current_password.encode(), lambda current: _check(
        ["cryptsetup", "luksAddKey", "--batch-mode", "--key-file", current,
         "--pbkdf", "pbkdf2", "--pbkdf-force-iterations", "1000",
         device, str(key_file)]
    ))
    (slot,) = active_slots(device) - before
    disk_key_slot_file().write_text(f"{slot}\n")
    logger.info("Disk key file enrolled in key slot %d", slot)


def backup_header(device: str) -> Path:
    """Save the LUKS header in ``STATE_DIR`` and keep the latest few."""
    backup = STATE_DIR / f"header-{datetime.now():%Y%m%d-%H%M%S}.img"
    _check(["cryptsetup", "luksHeaderBackup", device, "--header-backup-file", str(backup)])
    backup.chmod(0o600)
    for old in sorted(STATE_DIR.glob("header-*.img"))[:-HEADER_BACKUPS_KEPT]:
        old.unlink()
    return backup


def set_disk_password(device: str, password: str) -> bool:
    """Make ``password`` the only password of ``device``.

    Returns False when the disk already uses it. The key-file slot stays.
    """
    if accepts(device, password):
        return False
    key_file = disk_key_file()
    key_slot = int(disk_key_slot_file().read_text())
    backup = backup_header(device)
    logger.info("Disk header saved in %s", backup)

    before = active_slots(device)
    _with_key_file(password.encode(), lambda new: _check(
        ["cryptsetup", "luksAddKey", "--batch-mode", "--key-file", str(key_file),
         device, new]
    ))
    added = active_slots(device) - before
    if len(added) != 1:
        raise DiskPasswordError(f"expected one new key slot, found {sorted(added)}")
    (new_slot,) = added
    if not accepts(device, password, new_slot):
        raise DiskPasswordError("the new password does not open the disk; old passwords kept")

    for slot in sorted(before - {key_slot}):
        _check(["cryptsetup", "luksKillSlot", "--batch-mode", "--key-file", str(key_file),
                device, str(slot)])
    logger.info("Disk password changed (key slot %d); old slots removed", new_slot)
    return True


# --- Entry point for build.py ----------------------------------------------

def sync_disk_password(device: str, host: str) -> None:
    """Give ``device`` the synced password, if this machine can read it."""
    if not is_set_up():
        logger.info("Disk password sync not set up here: sudo python change_password.py setup")
        return
    password = decrypt_password(host)
    if password is None:
        logger.warning("No readable %s; disk password unchanged", encrypted_password_path(host))
        return
    synced_hash = login_password.read_synced_hash()
    if not synced_hash or not login_password.verify_password(password, synced_hash):
        logger.warning("Encrypted password does not match the synced hash; disk password unchanged")
        return
    if set_disk_password(device, password):
        logger.info("Disk password updated; the next boot asks for the new one")
    else:
        logger.info("Disk password already up to date")
