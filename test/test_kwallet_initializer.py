import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).parents[1]
MODULE_PATH = PROJECT_ROOT / "config/app/KWallet/initialize.py"
SPEC = importlib.util.spec_from_file_location("kwallet_initializer", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
initializer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(initializer)


class KWalletInitializerTests(unittest.TestCase):
    def test_existing_wallet_is_preserved_without_starting_a_daemon(self) -> None:
        with TemporaryDirectory() as temporary:
            wallet_dir = Path(temporary) / "kwalletd"
            wallet_dir.mkdir()
            wallet_path = wallet_dir / "kdewallet.kwl"
            original = b"existing wallet data".ljust(60, b"!")
            wallet_path.write_bytes(original)

            with (
                patch.object(initializer, "_wallet_dir", return_value=wallet_dir),
                patch.object(initializer, "_start_pam_mode") as start_pam_mode,
            ):
                self.assertTrue(initializer.initialize_wallet())

            self.assertEqual(wallet_path.read_bytes(), original)
            start_pam_mode.assert_not_called()

    def test_invalid_existing_wallet_is_not_replaced(self) -> None:
        with TemporaryDirectory() as temporary:
            wallet_dir = Path(temporary) / "kwalletd"
            wallet_dir.mkdir()
            wallet_path = wallet_dir / "kdewallet.kwl"
            original = b"partial wallet"
            wallet_path.write_bytes(original)

            with patch.object(initializer, "_wallet_dir", return_value=wallet_dir):
                with self.assertRaisesRegex(RuntimeError, "refusing to replace"):
                    initializer.initialize_wallet()

            self.assertEqual(wallet_path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
