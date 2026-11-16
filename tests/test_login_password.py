"""util/login_password.py: the login hash never comes from the repository."""

import ctypes
import ctypes.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import util.login_password as login_password

SHADOW = """root:!*:20000::::::
max:$y$j9T$salt$hash:20000:0:99999:7:::
locked:!:20000::::::
"""


def verify(password: str, password_hash: str) -> bool:
    libcrypt = ctypes.CDLL(ctypes.util.find_library("crypt") or "libcrypt.so.2")
    libcrypt.crypt.restype = ctypes.c_char_p
    libcrypt.crypt.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    return libcrypt.crypt(password.encode(), password_hash.encode()).decode() == password_hash


class LoginPasswordTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        shadow = Path(temporary.name) / "shadow"
        shadow.write_text(SHADOW)
        patcher = patch.object(login_password, "SHADOW_PATH", shadow)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_update_reuses_running_system_hash(self) -> None:
        with patch.object(login_password.getpass, "getpass") as ask:
            self.assertEqual(
                login_password.login_password_hash("update", "max"), "$y$j9T$salt$hash"
            )
        ask.assert_not_called()

    def test_locked_or_missing_entry_is_not_reused(self) -> None:
        self.assertIsNone(login_password.read_shadow_hash("locked"))
        self.assertIsNone(login_password.read_shadow_hash("nobody"))

    def test_install_asks_and_hashes_with_yescrypt(self) -> None:
        answers = ["", "first", "typo", "secret", "secret"]
        with patch.object(login_password.getpass, "getpass", side_effect=answers), \
                patch("builtins.print"):
            password_hash = login_password.login_password_hash("install", "max")
        self.assertTrue(password_hash.startswith("$y$"))
        self.assertTrue(verify("secret", password_hash))
        self.assertFalse(verify("first", password_hash))

    def test_update_without_usable_hash_asks(self) -> None:
        with patch.object(login_password.getpass, "getpass", side_effect=["pw", "pw"]), \
                patch("builtins.print"):
            password_hash = login_password.login_password_hash("update", "locked")
        self.assertTrue(verify("pw", password_hash))

    def test_repository_holds_no_password_hash(self) -> None:
        root = Path(__file__).resolve().parent.parent
        for toml in (root / "config").rglob("*.toml"):
            self.assertNotIn("password_hash", toml.read_text(), toml)


if __name__ == "__main__":
    unittest.main()
