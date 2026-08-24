import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


os_core = importlib.import_module("step.d_setup_os_core")


class OsCoreTests(unittest.TestCase):
    def test_macbook_refuses_a_different_same_release_usb_kernel(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            live_root = root / "live/usr/lib/modules"
            build_root = root / "build"
            live_dir = live_root / "6.1-cachyos-lts"
            build_dir = build_root / "usr/lib/modules/6.1-cachyos-lts"
            live_dir.mkdir(parents=True)
            build_dir.mkdir(parents=True)
            (build_root / "boot").mkdir(parents=True)
            (live_dir / "vmlinuz").write_bytes(b"live kernel")
            (build_dir / "vmlinuz").write_bytes(b"repository kernel")
            (build_root / "boot/vmlinuz-linux-cachyos-lts").write_bytes(
                b"repository kernel"
            )

            with patch.object(os_core, "run_cmd") as run_cmd:
                os_core._use_live_usb_kernel(
                    "cachyos-lts",
                    allow_version_mismatch=False,
                    live_modules_root=live_root,
                    build_root=build_root,
                )

            run_cmd.assert_not_called()
            self.assertEqual(
                (build_root / "boot/vmlinuz-linux-cachyos-lts").read_bytes(),
                b"repository kernel",
            )


if __name__ == "__main__":
    unittest.main()
