"""util/disk_password.py: the disk password follows the synced password.

``cryptsetup`` is replaced by ``FakeLuks``, which keeps key slots like a real
header; ``openssl`` runs for real.
"""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import util.disk_password as disk_password
import util.login_password as login_password

DEVICE = "/dev/fake-luks"
OLD = "old disk password"
NEW = "Xq7#vT2pL9!wR4zM8nB3cK6dF"


class FakeLuks:
    """Key slots of one LUKS header, driven by cryptsetup command lines."""

    def __init__(self, passwords: list[bytes]) -> None:
        self.slots = dict(enumerate(passwords))
        self.commands: list[str] = []

    def run(self, args: list[str], stdin: bytes | None = None):
        if args[0] != "cryptsetup":
            return subprocess.run(args, input=stdin, capture_output=True, check=False)
        action = args[1]
        self.commands.append(action)
        ok, stdout = True, b""
        if action == "luksDump":
            stdout = json.dumps({"keyslots": {str(n): {} for n in self.slots}}).encode()
        elif action == "open":
            key = stdin if args[args.index("--key-file") + 1] == "-" else None
            if "--key-slot" in args:
                ok = self.slots.get(int(args[args.index("--key-slot") + 1])) == key
            else:
                ok = key in self.slots.values()
        elif action == "luksAddKey":
            ok = self._authorized(args)
            if ok:
                self.slots[min(set(range(32)) - set(self.slots))] = Path(args[-1]).read_bytes()
        elif action == "luksKillSlot":
            slot = int(args[-1])
            ok = self._authorized(args) and slot in self.slots
            if ok:
                del self.slots[slot]
        elif action == "luksHeaderBackup":
            Path(args[args.index("--header-backup-file") + 1]).write_bytes(b"header")
        return subprocess.CompletedProcess(args, 0 if ok else 1, stdout, b"refused")

    def _authorized(self, args: list[str]) -> bool:
        return Path(args[args.index("--key-file") + 1]).read_bytes() in self.slots.values()


class DiskPasswordTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "state").mkdir(mode=0o700)
        self.secrets = root / "checkout/private/secrets"
        self.luks = FakeLuks([OLD.encode()])
        run_dir = root / "run"
        run_dir.mkdir()
        real_mkstemp = tempfile.mkstemp
        for target, name, value in (
            (disk_password, "STATE_DIR", root / "state"),
            (disk_password, "SECRETS_DIR", self.secrets),
            (disk_password, "_run", self.luks.run),
            (disk_password.tempfile, "mkstemp", lambda dir: real_mkstemp(dir=run_dir)),
            (login_password, "SYNCED_HASH_PATH", self.secrets / "login_password_hash"),
            (login_password, "SYNCED_HASH_PATHS", (self.secrets / "login_password_hash",)),
            (login_password, "SHADOW_PATH", root / "shadow"),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def set_up_machine(self, host: str = "desktop") -> None:
        disk_password.create_machine_key(host)
        disk_password.enroll_disk_key(DEVICE, OLD)

    def publish(self, password: str) -> None:
        """What change_password.py does on any machine."""
        login_password.write_synced_hash(login_password.hash_password(password))
        disk_password.encrypt_password(password, disk_password.registered_hosts())
        disk_password.write_change_note("legion")

    def set_shadow(self, password_hash: str) -> None:
        (login_password.SHADOW_PATH).write_text(f"max:{password_hash}:20000::::::\n")

    def build(self, answer: str | None = None, success: bool = True) -> tuple[str, list[str]]:
        """What build.py update does: decide, build, then set the disk.

        Returns the login hash of the new image and the questions asked.
        """
        questions: list[str] = []

        def ask(question: str) -> str:
            questions.append(question)
            if answer is None:
                raise EOFError
            return answer

        with patch("builtins.input", side_effect=ask):
            password_hash, disk = disk_password.update_password(DEVICE, "desktop", "max")
        if success:
            disk_password.apply_disk_password(DEVICE, disk)
        return password_hash, questions

    def disk_passwords(self) -> list[bytes]:
        key = disk_password.disk_key_file().read_bytes()
        return [value for value in self.luks.slots.values() if value != key]

    def test_setup_adds_a_key_file_slot_and_keeps_the_password(self) -> None:
        self.set_up_machine()
        self.assertEqual(len(self.luks.slots), 2)
        self.assertEqual(self.disk_passwords(), [OLD.encode()])
        self.assertEqual(disk_password.registered_hosts(), ["desktop"])

    def test_setup_refuses_a_wrong_password(self) -> None:
        with self.assertRaises(disk_password.DiskPasswordError):
            disk_password.enroll_disk_key(DEVICE, "wrong")
        self.assertEqual(list(self.luks.slots.values()), [OLD.encode()])

    def test_change_from_another_machine_needs_confirmation(self) -> None:
        self.set_up_machine()
        self.set_shadow("$y$old$hash")
        self.publish(NEW)
        self.luks.commands.clear()
        password_hash, questions = self.build("y")

        self.assertEqual(password_hash, login_password.read_synced_hash())
        self.assertEqual(self.disk_passwords(), [NEW.encode()])
        self.assertEqual(len(questions), 1)
        self.assertIn("from legion", questions[0])
        # Header saved before any change; old slot removed last.
        self.assertLess(self.luks.commands.index("luksHeaderBackup"),
                        self.luks.commands.index("luksAddKey"))
        self.assertEqual(self.luks.commands[-1], "luksKillSlot")

    def test_change_made_here_needs_no_confirmation(self) -> None:
        # change_password.py ran here: /etc/shadow already has the new hash.
        self.set_up_machine()
        self.publish(NEW)
        self.set_shadow(login_password.read_synced_hash())
        password_hash, questions = self.build(None)
        self.assertEqual(questions, [])
        self.assertEqual(password_hash, login_password.read_synced_hash())
        self.assertEqual(self.disk_passwords(), [NEW.encode()])

    def test_declined_change_keeps_both_passwords(self) -> None:
        self.set_up_machine()
        self.set_shadow("$y$old$hash")
        self.publish(NEW)
        for answer in ("n", "", None):  # no, Enter, no terminal
            with self.subTest(answer=answer), self.assertLogs(disk_password.logger, "WARNING"):
                password_hash, _ = self.build(answer)
                self.assertEqual(password_hash, "$y$old$hash")
                self.assertEqual(self.disk_passwords(), [OLD.encode()])

    def test_failed_build_changes_neither(self) -> None:
        self.set_up_machine()
        self.set_shadow("$y$old$hash")
        self.publish(NEW)
        self.build("y", success=False)
        self.assertEqual(self.disk_passwords(), [OLD.encode()])
        # The previous image keeps the old login hash; the next update asks again.
        password_hash, questions = self.build("y")
        self.assertEqual(len(questions), 1)
        self.assertEqual(self.disk_passwords(), [NEW.encode()])

    def test_second_update_changes_nothing(self) -> None:
        self.set_up_machine()
        self.publish(NEW)
        self.set_shadow(login_password.read_synced_hash())
        self.build()
        slots = dict(self.luks.slots)
        self.luks.commands.clear()
        _, questions = self.build()
        self.assertEqual(self.luks.slots, slots)
        self.assertEqual(questions, [])
        self.assertNotIn("luksAddKey", self.luks.commands)

    def test_interrupted_change_is_completed(self) -> None:
        # New password added earlier, old one never removed.
        self.set_up_machine()
        self.luks.slots[5] = NEW.encode()
        self.publish(NEW)
        self.set_shadow(login_password.read_synced_hash())
        self.luks.commands.clear()
        self.build()
        self.assertEqual(self.disk_passwords(), [NEW.encode()])
        self.assertNotIn("luksAddKey", self.luks.commands)

    def test_password_not_matching_the_synced_hash_is_not_applied(self) -> None:
        self.set_up_machine()
        self.publish(NEW)
        login_password.write_synced_hash(login_password.hash_password("other"))
        self.set_shadow(login_password.read_synced_hash())
        with self.assertLogs(disk_password.logger, "WARNING"):
            self.build()
        self.assertEqual(self.disk_passwords(), [OLD.encode()])

    def test_machine_without_setup_leaves_the_disk_alone(self) -> None:
        self.set_shadow("$y$old$hash")
        login_password.write_synced_hash(login_password.hash_password(NEW))
        self.build("y")
        self.assertEqual(self.luks.commands, [])

    def test_failed_disk_change_keeps_the_old_password(self) -> None:
        self.set_up_machine()
        self.publish(NEW)
        self.set_shadow(login_password.read_synced_hash())
        real_accepts = disk_password.accepts

        def new_slot_broken(device, password, slot=None):
            if slot is not None and password == NEW:
                return False
            return real_accepts(device, password, slot)

        with patch.object(disk_password, "accepts", new_slot_broken), \
                self.assertLogs(disk_password.logger, "ERROR"):
            self.build()
        self.assertIn(OLD.encode(), self.disk_passwords())

    def test_each_machine_reads_only_its_own_copy(self) -> None:
        self.set_up_machine("desktop")
        self.publish(NEW)
        self.assertEqual(disk_password.decrypt_password("desktop"), NEW)
        self.assertIsNone(disk_password.decrypt_password("legion"))
        ciphertext = disk_password.encrypted_password_path("desktop").read_bytes()
        self.assertNotIn(NEW.encode(), ciphertext)

    def test_secret_files_are_owner_only(self) -> None:
        self.set_up_machine()
        self.publish(NEW)
        for path in (disk_password.machine_private_key(), disk_password.machine_kem_private_key(),
                     disk_password.disk_key_file(),
                     disk_password.encrypted_password_path("desktop")):
            self.assertEqual(path.stat().st_mode & 0o077, 0, path)

    def test_the_copy_needs_both_ml_kem_and_rsa(self) -> None:
        self.set_up_machine()
        self.publish(NEW)
        ciphertext = disk_password.encrypted_password_path("desktop").read_bytes()
        self.assertTrue(ciphertext.startswith(disk_password.HYBRID_MAGIC))
        for key in (disk_password.machine_kem_private_key(), disk_password.machine_private_key()):
            with self.subTest(missing=key.name):
                saved = key.read_bytes()
                key.write_bytes(b"")
                self.assertIsNone(disk_password.decrypt_password("desktop"))
                key.write_bytes(saved)
        self.assertEqual(disk_password.decrypt_password("desktop"), NEW)

    def test_a_changed_copy_is_refused(self) -> None:
        self.set_up_machine()
        self.publish(NEW)
        path = disk_password.encrypted_password_path("desktop")
        data = bytearray(path.read_bytes())
        data[-1] ^= 1
        path.write_bytes(bytes(data))
        self.assertIsNone(disk_password.decrypt_password("desktop"))

    def make_rsa_only(self, host: str = "desktop") -> None:
        """A machine set up before ML-KEM: RSA key, RSA-OAEP copy."""
        disk_password.machine_kem_private_key().unlink()
        disk_password.kem_public_key_path(host).unlink()

    def test_a_machine_without_ml_kem_gets_an_rsa_copy_until_it_updates(self) -> None:
        self.set_up_machine()
        self.make_rsa_only()
        with self.assertLogs(disk_password.logger, "WARNING"):
            self.publish(NEW)
        path = disk_password.encrypted_password_path("desktop")
        self.assertFalse(path.read_bytes().startswith(disk_password.HYBRID_MAGIC))
        self.assertEqual(disk_password.decrypt_password("desktop"), NEW)

        # Its next update adds its ML-KEM key and rewrites its own copy.
        self.set_shadow(login_password.read_synced_hash())
        self.build()
        self.assertTrue(disk_password.kem_public_key_path("desktop").is_file())
        self.assertTrue(path.read_bytes().startswith(disk_password.HYBRID_MAGIC))
        self.assertEqual(disk_password.decrypt_password("desktop"), NEW)
        self.assertEqual(self.disk_passwords(), [NEW.encode()])

    def test_upgrade_also_when_the_disk_already_has_the_password(self) -> None:
        self.set_up_machine()
        self.make_rsa_only()
        with self.assertLogs(disk_password.logger, "WARNING"):
            self.publish(OLD)
        self.set_shadow(login_password.read_synced_hash())
        self.build()
        path = disk_password.encrypted_password_path("desktop")
        self.assertTrue(path.read_bytes().startswith(disk_password.HYBRID_MAGIC))
        self.assertEqual(self.disk_passwords(), [OLD.encode()])


if __name__ == "__main__":
    unittest.main()
