"""Keep each machine's disk (LUKS) password equal to the synced login password.

A hash cannot give back a password, so ``change_password.py`` also stores the
password itself in ``private/secrets/disk_password/<host>.enc``, encrypted for each
machine's own keys. ``build.py update`` decrypts this machine's copy and, if
the disk does not accept it yet, swaps it in.

The encryption is a hybrid of ML-KEM-1024 and RSA-4096 (OAEP): reading the
password takes breaking both. ``private/secrets/`` lies in Proton Drive, whose own
encryption is X25519, so a copy recorded today must also hold against an
attack that breaks 256-bit elliptic curves or comes with a quantum computer
(the NSA's post-quantum advisory, December 2026). Each machine's two secrets
are combined (SHA3-256) into a one-time key, which encrypts (SHAKE256) and
authenticates (HMAC-SHA256) the password. A machine set up before this (an
RSA key only, the older RSA-OAEP file) gets its ML-KEM key and rewrites its
own copy at its next ``build.py update``.

To change a disk password, cryptsetup needs a key that already works. Each
machine gets one once (``sudo python change_password.py setup``): a random
key file in a LUKS key slot of its own. It lives with the machine's private
key in ``STATE_DIR``, a root-only persisted directory inside the encrypted
disk.

Anyone who can write to Proton Drive could plant a password of their own, so
``build.py update`` applies a password that this machine has not taken yet
only after you confirm it (``update_password``). ``change_password.py`` records when and where it ran
(``private/secrets/password_changed``) for that question.

Order of a change, so that a failure never leaves the disk without a working
password: back up the header, add the new password, check it, and only then
remove the old password slots. The key-file slot is never removed.
"""

import hashlib
import hmac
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


def machine_kem_private_key() -> Path:
    return STATE_DIR / "machine_key.ml-kem-1024.pem"


def disk_key_file() -> Path:
    return STATE_DIR / "disk_key"


def disk_key_slot_file() -> Path:
    return STATE_DIR / "disk_key.slot"


def public_key_path(host: str) -> Path:
    return SECRETS_DIR / "machine_keys" / f"{host}.pem"


def kem_public_key_path(host: str) -> Path:
    return SECRETS_DIR / "machine_keys" / f"{host}.ml-kem-1024.pub"


def encrypted_password_path(host: str) -> Path:
    return SECRETS_DIR / "disk_password" / f"{host}.enc"


def change_note_path() -> Path:
    return SECRETS_DIR / "password_changed"


def write_change_note(host: str) -> None:
    """Record when and on which machine the password was changed."""
    _write_synced(change_note_path(), f"{datetime.now():%Y-%m-%d %H:%M} from {host}\n".encode())


def read_change_note() -> str:
    try:
        return change_note_path().read_text().strip()
    except FileNotFoundError:
        return "at an unknown date"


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

HYBRID_MAGIC = b"x86-64-setup disk password: ML-KEM-1024 + RSA-4096\n"
_RSA_OAEP = ["-pkeyopt", "rsa_padding_mode:oaep", "-pkeyopt", "rsa_oaep_md:sha256"]


def create_machine_key(host: str) -> None:
    """Create this machine's key pairs (once each) and publish the public keys."""
    for private_key, public_key, generate in (
        (machine_private_key(), public_key_path(host),
         ["-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:4096"]),
        (machine_kem_private_key(), kem_public_key_path(host), ["-algorithm", "ML-KEM-1024"]),
    ):
        if not private_key.is_file():
            old_umask = os.umask(0o077)
            try:
                _check(["openssl", "genpkey", *generate, "-out", str(private_key)])
            finally:
                os.umask(old_umask)
        _write_synced(public_key, _check(["openssl", "pkey", "-in", str(private_key), "-pubout"]))


def encrypt_password(password: str, hosts: list[str]) -> None:
    """Store ``password`` encrypted for each machine in ``hosts``."""
    for host in hosts:
        if kem_public_key_path(host).is_file():
            ciphertext = _encrypt_hybrid(password.encode(), host)
        else:
            # Not updated since ML-KEM came: its next update upgrades it.
            logger.warning("%s has no ML-KEM key yet: its copy is RSA only", host)
            ciphertext = _check(
                ["openssl", "pkeyutl", "-encrypt", "-pubin",
                 "-inkey", str(public_key_path(host)), *_RSA_OAEP],
                password.encode(),
            )
        _write_synced(encrypted_password_path(host), ciphertext)


def decrypt_password(host: str) -> str | None:
    """Return this machine's copy of the password, or None if unreadable."""
    path = encrypted_password_path(host)
    if not path.is_file() or not machine_private_key().is_file():
        return None
    data = path.read_bytes()
    if data.startswith(HYBRID_MAGIC):
        plaintext = _decrypt_hybrid(data)
    else:
        plaintext = _rsa_decrypt(data)
    return None if plaintext is None else plaintext.decode()


def _is_hybrid(host: str) -> bool:
    path = encrypted_password_path(host)
    with path.open("rb") as file:
        return file.read(len(HYBRID_MAGIC)) == HYBRID_MAGIC


def _keys(kem_secret: bytes, rsa_secret: bytes, kem_ciphertext: bytes,
          rsa_ciphertext: bytes) -> tuple[bytes, bytes]:
    """The one-time encryption and MAC keys, from both machines' secrets."""
    key = hashlib.sha3_256(
        HYBRID_MAGIC + kem_secret + rsa_secret + kem_ciphertext + rsa_ciphertext
    ).digest()
    return (hashlib.sha3_256(b"encrypt" + key).digest(),
            hashlib.sha3_256(b"authenticate" + key).digest())


def _xor(data: bytes, key: bytes) -> bytes:
    stream = hashlib.shake_256(key).digest(len(data))
    return bytes(a ^ b for a, b in zip(data, stream))


def _framed(*parts: bytes) -> bytes:
    return b"".join(len(part).to_bytes(4) + part for part in parts)


def _unframed(data: bytes, count: int) -> list[bytes] | None:
    parts = []
    for _ in range(count):
        if len(data) < 4 or len(data) < 4 + int.from_bytes(data[:4]):
            return None
        length = int.from_bytes(data[:4])
        parts.append(data[4:4 + length])
        data = data[4 + length:]
    return parts if not data else None


def _encrypt_hybrid(plaintext: bytes, host: str) -> bytes:
    with tempfile.TemporaryDirectory() as directory:
        # The encapsulation (public) goes to a file, the secret to the pipe.
        kem_ciphertext_path = Path(directory) / "kem"
        kem_secret = _check(
            ["openssl", "pkeyutl", "-encap", "-pubin", "-inkey", str(kem_public_key_path(host)),
             "-out", str(kem_ciphertext_path), "-secret", "/dev/stdout"]
        )
        kem_ciphertext = kem_ciphertext_path.read_bytes()
    rsa_secret = os.urandom(32)
    rsa_ciphertext = _check(
        ["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(public_key_path(host)),
         *_RSA_OAEP],
        rsa_secret,
    )
    if len(kem_secret) != 32:
        raise DiskPasswordError("openssl pkeyutl -encap gave no 32-byte secret")
    encryption, authentication = _keys(kem_secret, rsa_secret, kem_ciphertext, rsa_ciphertext)
    body = _xor(plaintext, encryption)
    tag = hmac.digest(authentication, body, "sha256")
    return HYBRID_MAGIC + _framed(kem_ciphertext, rsa_ciphertext, tag, body)


def _decrypt_hybrid(data: bytes) -> bytes | None:
    parts = _unframed(data[len(HYBRID_MAGIC):], 4)
    if parts is None or not machine_kem_private_key().is_file():
        return None
    kem_ciphertext, rsa_ciphertext, tag, body = parts
    result = _run(["openssl", "pkeyutl", "-decap", "-inkey", str(machine_kem_private_key()),
                   "-in", "-", "-secret", "/dev/stdout"], kem_ciphertext)
    rsa_secret = _rsa_decrypt(rsa_ciphertext)
    if result.returncode != 0 or len(result.stdout) != 32 or rsa_secret is None:
        return None
    encryption, authentication = _keys(result.stdout, rsa_secret, kem_ciphertext, rsa_ciphertext)
    if not hmac.compare_digest(hmac.digest(authentication, body, "sha256"), tag):
        return None
    return _xor(body, encryption)


def _rsa_decrypt(ciphertext: bytes) -> bytes | None:
    result = _run(["openssl", "pkeyutl", "-decrypt", "-inkey", str(machine_private_key()),
                   *_RSA_OAEP, "-in", "-"], ciphertext)
    return result.stdout if result.returncode == 0 else None


def _write_synced(path: Path, content: bytes) -> None:
    """Write a file under ``private/secrets/``, owned by the checkout's owner."""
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


def _password_slots(device: str) -> list[int]:
    """Return the key slots other than this machine's key-file slot."""
    key_slot = int(disk_key_slot_file().read_text())
    return sorted(active_slots(device) - {key_slot})


def disk_uses_only(device: str, password: str) -> bool:
    """Return whether ``password`` is the disk's one and only password."""
    slots = _password_slots(device)
    return len(slots) == 1 and accepts(device, password, slots[0])


def set_disk_password(device: str, password: str) -> bool:
    """Make ``password`` the only password of ``device``.

    Returns False when it already is. The key-file slot stays. A change that
    was interrupted earlier (new password added, old one not yet removed) is
    completed.
    """
    if disk_uses_only(device, password):
        return False
    key_file = disk_key_file()
    backup = backup_header(device)
    logger.info("Disk header saved in %s", backup)

    before = _password_slots(device)
    matching = [slot for slot in before if accepts(device, password, slot)]
    if matching:
        keep = matching[0]
    else:
        _with_key_file(password.encode(), lambda new: _check(
            ["cryptsetup", "luksAddKey", "--batch-mode", "--key-file", str(key_file),
             device, new]
        ))
        added = set(_password_slots(device)) - set(before)
        if len(added) != 1:
            raise DiskPasswordError(f"expected one new key slot, found {sorted(added)}")
        (keep,) = added
        if not accepts(device, password, keep):
            raise DiskPasswordError("the new password does not open the disk; old passwords kept")

    for slot in before:
        if slot != keep:
            _check(["cryptsetup", "luksKillSlot", "--batch-mode", "--key-file", str(key_file),
                    device, str(slot)])
    logger.info("Disk password set (key slot %d); other password slots removed", keep)
    return True


# --- Entry points ------------------------------------------------------------

def update_password(device: str, host: str, username: str) -> tuple[str, str | None]:
    """Decide the password for ``build.py update``.

    Returns the login hash for the new image and the disk password to set
    once the build has succeeded (None: leave the disk alone), so that the
    two always change together. A synced password that differs from this
    machine's login hash is taken only if you confirm it; declining, or no
    terminal to answer on, keeps this machine's current password for both.
    """
    synced = login_password.read_synced_hash()
    current = login_password.read_shadow_hash(username)
    if not synced or not current:
        return login_password.login_password_hash("update", username), None

    disk_password = _pending_disk_password(device, host, synced)
    if synced == current:
        # Only root writes /etc/shadow: this machine already took this
        # password (change_password.py ran here), so it needs no question.
        return current, disk_password
    if not _confirm(f"The password was changed {read_change_note()}. "
                    "Apply it to this machine? [y/N] "):
        logger.warning("Password change not applied; this machine keeps its password")
        return current, None
    return synced, disk_password


def apply_disk_password(device: str, password: str | None) -> None:
    """Set the disk password chosen by ``update_password``, after the build.

    On failure the new image already has the new login password: the next
    update notices that the disk differs and tries again.
    """
    if password is None:
        return
    try:
        set_disk_password(device, password)
        logger.info("Disk password updated; the next boot asks for the new one")
    except DiskPasswordError as error:
        logger.error("Disk password NOT changed (%s): the next boot still asks for "
                     "the old one; the next update tries again", error)


def _pending_disk_password(device: str, host: str, synced_hash: str | None) -> str | None:
    """Return the synced password if the disk should take it, else None."""
    if not is_set_up():
        logger.info("Disk password sync not set up here: sudo python change_password.py setup")
        return None
    password = decrypt_password(host)
    if password is None:
        logger.warning("No readable %s; disk password unchanged", encrypted_password_path(host))
        return None
    if not synced_hash or not login_password.verify_password(password, synced_hash):
        logger.warning("Encrypted password does not match the synced hash; disk password unchanged")
        return None
    if not _is_hybrid(host):
        # Set up before ML-KEM: add its key and rewrite this machine's copy.
        create_machine_key(host)
        encrypt_password(password, [host])
        logger.info("Disk password copy re-encrypted with ML-KEM-1024 + RSA-4096")
    if disk_uses_only(device, password):
        return None
    return password


def _confirm(question: str) -> bool:
    try:
        return input(question).strip().lower() in ("y", "yes")
    except EOFError:
        return False
