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
        self.secrets = root / "checkout/secrets"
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

    def update(self, answer: str | None) -> tuple[str, list[str]]:
        """Run build.py's update_password, answering the question with ``answer``."""
        questions: list[str] = []

        def ask(question: str) -> str:
            questions.append(question)
            if answer is None:
                raise EOFError
            return answer

        with patch("builtins.input", side_effect=ask):
            password_hash = disk_password.update_password(DEVICE, "desktop", "max")
        return password_hash, questions

    def test_setup_adds_a_key_file_slot_and_keeps_the_password(self) -> None:
        self.set_up_machine()
        self.assertEqual(len(self.luks.slots), 2)
        self.assertIn(OLD.encode(), self.luks.slots.values())
        self.assertEqual(disk_password.registered_hosts(), ["desktop"])

    def test_setup_refuses_a_wrong_password(self) -> None:
        with self.assertRaises(disk_password.DiskPasswordError):
            disk_password.enroll_disk_key(DEVICE, "wrong")
        self.assertEqual(list(self.luks.slots.values()), [OLD.encode()])

    def test_update_swaps_in_the_new_password(self) -> None:
        self.set_up_machine()
        self.publish(NEW)
        self.luks.commands.clear()
        disk_password.sync_disk_password(DEVICE, "desktop")

        values = list(self.luks.slots.values())
        self.assertIn(NEW.encode(), values)
        self.assertNotIn(OLD.encode(), values)
        self.assertIn(disk_password.disk_key_file().read_bytes(), values)
        # Header saved before any change; old slot removed last.
        self.assertLess(self.luks.commands.index("luksHeaderBackup"),
                        self.luks.commands.index("luksAddKey"))
        self.assertEqual(self.luks.commands[-1], "luksKillSlot")

    def test_second_update_changes_nothing(self) -> None:
        self.set_up_machine()
        self.publish(NEW)
        disk_password.sync_disk_password(DEVICE, "desktop")
        slots = dict(self.luks.slots)
        self.luks.commands.clear()
        disk_password.sync_disk_password(DEVICE, "desktop")
        self.assertEqual(self.luks.slots, slots)
        self.assertNotIn("luksAddKey", self.luks.commands)

    def test_update_applies_a_change_once_confirmed(self) -> None:
        self.set_up_machine()
        self.set_shadow("$y$old$hash")
        self.publish(NEW)
        password_hash, questions = self.update("y")
        self.assertEqual(password_hash, login_password.read_synced_hash())
        self.assertIn(NEW.encode(), self.luks.slots.values())
        self.assertNotIn(OLD.encode(), self.luks.slots.values())
        self.assertEqual(len(questions), 1)
        self.assertIn("from legion", questions[0])

    def test_declined_change_keeps_this_machine_password(self) -> None:
        self.set_up_machine()
        self.set_shadow("$y$old$hash")
        self.publish(NEW)
        for answer in ("n", "", None):  # no, Enter, no terminal
            with self.subTest(answer=answer), self.assertLogs(disk_password.logger, "WARNING"):
                password_hash, _ = self.update(answer)
                self.assertEqual(password_hash, "$y$old$hash")
                self.assertIn(OLD.encode(), self.luks.slots.values())
                self.assertNotIn(NEW.encode(), self.luks.slots.values())

    def test_nothing_changed_asks_nothing(self) -> None:
        self.set_up_machine()
        self.publish(NEW)
        self.set_shadow(login_password.read_synced_hash())
        self.update("y")  # first sync of the disk
        password_hash, questions = self.update(None)
        self.assertEqual(password_hash, login_password.read_synced_hash())
        self.assertEqual(questions, [])

    def test_login_only_change_is_also_confirmed(self) -> None:
        self.set_shadow("$y$old$hash")
        login_password.write_synced_hash(login_password.hash_password(NEW))
        with self.assertLogs(disk_password.logger, "WARNING"):
            password_hash, questions = self.update("n")
        self.assertEqual(password_hash, "$y$old$hash")
        self.assertEqual(len(questions), 1)

    def test_password_not_matching_the_synced_hash_is_not_applied(self) -> None:
        self.set_up_machine()
        self.publish(NEW)
        login_password.write_synced_hash(login_password.hash_password("other"))
        with self.assertLogs(disk_password.logger, "WARNING"):
            disk_password.sync_disk_password(DEVICE, "desktop")
        self.assertIn(OLD.encode(), self.luks.slots.values())

    def test_machine_without_setup_is_left_alone(self) -> None:
        disk_password.sync_disk_password(DEVICE, "desktop")
        self.assertEqual(self.luks.commands, [])

    def test_failed_check_keeps_the_old_password(self) -> None:
        self.set_up_machine()
        self.publish(NEW)
        real_accepts = disk_password.accepts

        def new_slot_broken(device, password, slot=None):
            return False if slot is not None else real_accepts(device, password)

        with patch.object(disk_password, "accepts", new_slot_broken), \
                self.assertRaises(disk_password.DiskPasswordError):
            disk_password.sync_disk_password(DEVICE, "desktop")
        self.assertIn(OLD.encode(), self.luks.slots.values())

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
        for path in (disk_password.machine_private_key(), disk_password.disk_key_file(),
                     disk_password.encrypted_password_path("desktop")):
            self.assertEqual(path.stat().st_mode & 0o077, 0, path)


if __name__ == "__main__":
    unittest.main()
