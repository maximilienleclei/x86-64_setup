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
ROOT = Path(__file__).resolve().parent.parent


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
        self.synced = root / "checkout/private/secrets/login_password_hash"
        self.main = root / "main/private/secrets/login_password_hash"
        for name, value in (
            ("SHADOW_PATH", shadow),
            ("SYNCED_HASH_PATH", self.synced),
            ("SYNCED_HASH_PATHS", (self.synced, self.main)),
        ):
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

    def test_worktree_falls_back_to_main_checkout(self) -> None:
        self.main.parent.mkdir(parents=True)
        self.main.write_text(SYNCED + "\n")
        self.assertEqual(self.update_hash(), SYNCED)

    def test_install_uses_synced_hash_from_usb_copy(self) -> None:
        login_password.write_synced_hash(SYNCED)
        with patch.object(login_password.getpass, "getpass") as ask:
            self.assertEqual(login_password.login_password_hash("install", "max"), SYNCED)
        ask.assert_not_called()

    def test_synced_file_is_owner_only(self) -> None:
        login_password.write_synced_hash(SYNCED)
        self.assertEqual(self.synced.stat().st_mode & 0o777, 0o600)

    def test_update_without_synced_file_reuses_running_system_hash(self) -> None:
        self.assertEqual(self.update_hash(), "$y$j9T$current$hash")

    def test_invalid_synced_file_is_ignored(self) -> None:
        self.synced.parent.mkdir(parents=True)
        self.synced.write_text("$y$x'; rm -rf / #\n")
        with self.assertLogs(login_password.logger, "WARNING"):
            self.assertEqual(self.update_hash(), "$y$j9T$current$hash")

    def test_write_rejects_non_hash(self) -> None:
        with self.assertRaises(ValueError):
            login_password.write_synced_hash("plain password")

    def test_locked_or_missing_entry_is_not_reused(self) -> None:
        self.assertIsNone(login_password.read_shadow_hash("locked"))
        self.assertIsNone(login_password.read_shadow_hash("nobody"))

    def test_install_without_synced_hash_asks_and_hashes_with_yescrypt(self) -> None:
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

    def test_install_asks_once_and_checks_against_synced_hash(self) -> None:
        login_password.write_synced_hash(login_password.hash_password("right"))
        with patch.object(login_password.getpass, "getpass", side_effect=["typo", "right"]) as ask, \
                patch("builtins.print"):
            password, password_hash = login_password.install_password("max")
        self.assertEqual(password, "right")
        self.assertEqual(password_hash, login_password.read_synced_hash())
        self.assertEqual(ask.call_count, 2)

    def test_install_without_synced_hash_asks_twice(self) -> None:
        with patch.object(login_password.getpass, "getpass", side_effect=["pw", "pw"]):
            password, password_hash = login_password.install_password("max")
        self.assertEqual(password, "pw")
        self.assertTrue(verify("pw", password_hash))

    def test_secret_file_is_git_ignored(self) -> None:
        ignored = (ROOT / ".gitignore").read_text().splitlines()
        self.assertIn(f"{login_password.SECRET_RELATIVE_PATH.parts[0]}/", ignored)

    def test_repository_holds_no_password_hash(self) -> None:
        for toml in (ROOT / "config").rglob("*.toml"):
            self.assertNotIn("password_hash", toml.read_text(), toml)


if __name__ == "__main__":
    unittest.main()
