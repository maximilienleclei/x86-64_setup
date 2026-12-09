import importlib
import subprocess
import tempfile
import unittest
from pathlib import Path

mounts = importlib.import_module("build.b_create_mount_subvolumes")
persistence = importlib.import_module("build.c_mount_persisting_dirs")


class MachineIdentityTests(unittest.TestCase):
    def test_update_adopts_installed_identity_and_reuses_it(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            installed = root / "@/etc/machine-id"
            installed.parent.mkdir(parents=True)
            identity = "1234567890abcdef" * 2 + "\n"
            installed.write_text(identity)
            mounts._preserve_machine_identity(root, "update")
            installed.write_text("f" * 32 + "\n")
            mounts._preserve_machine_identity(root, "update")
            self.assertEqual((root / "@persist/etc/machine-id").read_text(), identity)
            self.assertEqual((root / "@build/etc/machine-id").read_text(), identity)

    def test_fresh_install_gets_its_own_stable_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            mounts._preserve_machine_identity(root, "install")
            identity = (root / "@persist/etc/machine-id").read_text()
            self.assertRegex(identity, r"^[0-9a-f]{32}\n$")
            mounts._preserve_machine_identity(root, "install")
            self.assertEqual((root / "@build/etc/machine-id").read_text(), identity)

    def test_invalid_identity_is_not_silently_replaced(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            identity = root / "@persist/etc/machine-id"
            identity.parent.mkdir(parents=True)
            identity.write_text("invalid\n")
            with self.assertRaises(RuntimeError):
                mounts._preserve_machine_identity(root, "update")
            self.assertEqual(identity.read_text(), "invalid\n")

    def test_cleanup_preserves_machine_id_but_removes_other_unconfigured_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "etc").mkdir()
            (root / "etc/machine-id").write_text("keep")
            (root / "etc/obsolete").write_text("remove")
            script = persistence._generate_cleanup_bash_section(["/home/max/app"])
            # Run the actual cleanup in a temporary tree rather than /persist.
            script = script.replace("/persist", str(root))
            subprocess.run(["bash", "-c", script], check=True, capture_output=True)
            self.assertEqual((root / "etc/machine-id").read_text(), "keep")
            self.assertFalse((root / "etc/obsolete").exists())
