"""util/login_password.py: the login hash never comes from the repository."""

import ctypes
import ctypes.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import util.login_password as login_password

SHADOW = """root:!*:20000::::::
max:$y$j9T$current$hash:20000:0:99999:7:::
locked:!:20000::::::
"""
SYNCED = "$y$j9T$synced$hash"
REAL_SYNCED_HASH_PATH = login_password.SYNCED_HASH_PATH


def verify(password: str, password_hash: str) -> bool:
    libcrypt = ctypes.CDLL(ctypes.util.find_library("crypt") or "libcrypt.so.2")
    libcrypt.crypt.restype = ctypes.c_char_p
    libcrypt.crypt.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    return libcrypt.crypt(password.encode(), password_hash.encode()).decode() == password_hash


class LoginPasswordTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        shadow = root / "shadow"
        shadow.write_text(SHADOW)
        self.synced = root / "secrets" / "login_password_hash"
        for name, value in (("SHADOW_PATH", shadow), ("SYNCED_HASH_PATH", self.synced)):
            patcher = patch.object(login_password, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def update_hash(self, username: str = "max") -> str:
        with patch.object(login_password.getpass, "getpass") as ask:
            password_hash = login_password.login_password_hash("update", username)
        ask.assert_not_called()
        return password_hash

    def test_update_prefers_synced_hash(self) -> None:
        login_password.write_synced_hash(SYNCED)
        self.assertEqual(self.update_hash(), SYNCED)

    def test_synced_file_is_owner_only(self) -> None:
        login_password.write_synced_hash(SYNCED)
        self.assertEqual(self.synced.stat().st_mode & 0o777, 0o600)

    def test_update_without_synced_file_reuses_running_system_hash(self) -> None:
        self.assertEqual(self.update_hash(), "$y$j9T$current$hash")

    def test_invalid_synced_file_is_ignored(self) -> None:
        self.synced.parent.mkdir()
        self.synced.write_text("$y$x'; rm -rf / #\n")
        with self.assertLogs(login_password.logger, "WARNING"):
            self.assertEqual(self.update_hash(), "$y$j9T$current$hash")

    def test_write_rejects_non_hash(self) -> None:
        with self.assertRaises(ValueError):
            login_password.write_synced_hash("plain password")

    def test_locked_or_missing_entry_is_not_reused(self) -> None:
        self.assertIsNone(login_password.read_shadow_hash("locked"))
        self.assertIsNone(login_password.read_shadow_hash("nobody"))

    def test_install_asks_and_hashes_with_yescrypt(self) -> None:
        login_password.write_synced_hash(SYNCED)
        answers = ["", "first", "typo", "secret", "secret"]
        with patch.object(login_password.getpass, "getpass", side_effect=answers), \
                patch("builtins.print"):
            password_hash = login_password.login_password_hash("install", "max")
        self.assertTrue(password_hash.startswith("$y$"))
        self.assertTrue(verify("secret", password_hash))
        self.assertFalse(verify("first", password_hash))

    def test_update_without_any_hash_asks(self) -> None:
        with patch.object(login_password.getpass, "getpass", side_effect=["pw", "pw"]), \
                patch("builtins.print"):
            password_hash = login_password.login_password_hash("update", "locked")
        self.assertTrue(verify("pw", password_hash))

    def test_repository_holds_no_password_hash(self) -> None:
        root = Path(__file__).resolve().parent.parent
        self.assertFalse(REAL_SYNCED_HASH_PATH.is_relative_to(root))
        for toml in (root / "config").rglob("*.toml"):
            self.assertNotIn("password_hash", toml.read_text(), toml)


if __name__ == "__main__":
    unittest.main()
