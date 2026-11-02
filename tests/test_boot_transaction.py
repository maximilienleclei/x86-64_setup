import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from util import boot_transaction as transaction

mounts = importlib.import_module("step.b_create_mount_subvolumes")
core = importlib.import_module("step.d_setup_os_core")
cleanup = importlib.import_module("step.z_cleanup")
bootloader = importlib.import_module("step.f_setup_bootloader")


class BootTransactionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.build, self.esp, self.backup = root / "build", root / "esp", root / "backup"
        for relative, content in {
            "boot/vmlinuz-test": b"new-kernel",
            "boot/initramfs-test.img": b"new-initramfs",
            "boot/loader/entries/arch.conf": b"title Arch\nlinux /vmlinuz-test\ninitrd /initramfs-test.img\noptions root=/dev/mapper/root\n",
            "boot/loader/loader.conf": b"default arch.conf\n",
            "usr/lib/modules/test-version/vmlinuz": b"new-kernel",
            "usr/lib/systemd/boot/efi/systemd-bootx64.efi": b"new-loader",
        }.items():
            target = self.build / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        self.esp.mkdir()
        (self.esp / "vmlinuz-old").write_bytes(b"working-kernel")
        (self.esp / "loader/entries").mkdir(parents=True)
        (self.esp / "loader/entries/arch.conf").write_text("linux /vmlinuz-old\n")
        (self.esp / "unrelated.log").write_bytes(b"preserve-me")
        self.original = self.contents(self.esp)
        self.addCleanup(patch.stopall)
        patch.object(transaction.os, "sync").start()
        patch.object(transaction.subprocess, "check_output", side_effect=lambda args, **kw:
                     "Kernel: test-version\n" if "-a" in args else
                     "hooks/encrypt\nhooks/impermanence\nhooks/bootlog\n").start()

    def contents(self, root):
        return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    def publish(self):
        return transaction.boot_files_transaction(self.build, self.esp, self.backup)

    def test_missing_image_never_changes_esp(self):
        (self.build / "boot/initramfs-test.img").unlink()
        with self.assertRaisesRegex(RuntimeError, "Missing or empty"):
            with self.publish():
                self.fail("Invalid build was published")
        self.assertEqual(self.contents(self.esp), self.original)
        self.assertFalse(self.backup.exists())

    def test_mismatched_kernel_never_changes_esp(self):
        (self.build / "usr/lib/modules/test-version/vmlinuz").write_bytes(b"wrong")
        with self.assertRaisesRegex(RuntimeError, "module tree"):
            with self.publish():
                pass
        self.assertEqual(self.contents(self.esp), self.original)

    def test_mismatched_initramfs_never_changes_esp(self):
        transaction.subprocess.check_output.side_effect = None
        transaction.subprocess.check_output.return_value = "Kernel: wrong-version\n"
        with self.assertRaisesRegex(RuntimeError, "versions differ"):
            with self.publish():
                pass
        self.assertEqual(self.contents(self.esp), self.original)

    def test_full_esp_preserves_working_files(self):
        with patch.object(transaction.shutil, "disk_usage") as usage:
            usage.return_value.free = 0
            with self.assertRaisesRegex(RuntimeError, "Insufficient"):
                with self.publish():
                    pass
        self.assertEqual(self.contents(self.esp), self.original)

    def test_failed_root_promotion_or_interrupt_restores_esp(self):
        for error in (RuntimeError("snapshot failed"), SystemExit(1), KeyboardInterrupt()):
            with self.subTest(error=type(error).__name__):
                with self.assertRaises(type(error)):
                    with self.publish():
                        raise error
                self.assertEqual(self.contents(self.esp), self.original)
                self.assertTrue(self.backup.exists())
                import shutil
                shutil.rmtree(self.backup)

    def test_copy_failure_restores_esp(self):
        original = transaction._replace_file
        failed = False
        def interrupted(source, target):
            nonlocal failed
            if source == self.build / "boot/vmlinuz-test" and not failed:
                failed = True
                raise OSError("write failed")
            original(source, target)
        with patch.object(transaction, "_replace_file", side_effect=interrupted):
            with self.assertRaisesRegex(OSError, "write failed"):
                with self.publish():
                    pass
        self.assertEqual(self.contents(self.esp), self.original)

    def test_success_keeps_one_entry_and_removes_temporary_backup(self):
        with self.publish():
            self.assertTrue(self.backup.exists())
        self.assertFalse(self.backup.exists())
        self.assertFalse((self.esp / "vmlinuz-old").exists())
        self.assertEqual((self.esp / "unrelated.log").read_bytes(), b"preserve-me")
        self.assertEqual([p.name for p in (self.esp / "loader/entries").iterdir()], ["arch.conf"])
        self.assertEqual((self.esp / "EFI/BOOT/BOOTX64.EFI").read_bytes(), b"new-loader")

    def test_leftover_backup_blocks_overwrite(self):
        self.backup.mkdir()
        with self.assertRaisesRegex(RuntimeError, "Unfinished"):
            with self.publish():
                pass
        self.assertEqual(self.contents(self.esp), self.original)

    def test_build_mounts_never_mount_esp(self):
        with patch.object(mounts, "BUILD_ROOT", self.build), patch.object(mounts, "run_cmd") as run:
            mounts._mount_build_environment("/dev/test")
        commands = [call.args[0] for call in run.call_args_list]
        self.assertFalse(any(str(self.build / "boot") in command for command in commands))

    def test_os_bootstrap_does_not_clear_boot_files(self):
        with patch.object(core, "_copy_package_configs"), patch.object(core, "run_cmd") as run:
            core.d_setup_os_core(["linux"], "desktop")
        self.assertFalse(any("rm -rf" in call.args[0] for call in run.call_args_list))

    def test_snapshot_failure_leaves_working_clean_in_place(self):
        with patch.object(cleanup, "run_cmd", side_effect=SystemExit(1)) as run:
            with self.assertRaises(SystemExit):
                cleanup._promote_build_to_clean(self.build)
        self.assertEqual(run.call_count, 1)
        self.assertIn("snapshot", run.call_args.args[0])

    def test_staged_boot_still_gets_real_efi_uuid_in_fstab(self):
        fstab = self.build / "etc/fstab"
        fstab.parent.mkdir()
        fstab.write_text("UUID=root / btrfs defaults 0 0\n")
        with patch.object(bootloader, "build_path", return_value=fstab), patch(
            "subprocess.check_output", return_value="real-efi-uuid\n"
        ):
            bootloader._configure_boot_fstab("/dev/test")
        self.assertIn("UUID=real-efi-uuid /boot vfat", fstab.read_text())
        self.assertIn("UUID=root / btrfs", fstab.read_text())


class BootMountGuardTests(unittest.TestCase):
    def test_bootstrap_refuses_a_mounted_boot_partition(self):
        with patch.object(Path, "is_mount", return_value=True), patch.object(core, "run_cmd") as run:
            with self.assertRaisesRegex(RuntimeError, "mounted /boot"):
                core.d_setup_os_core(["linux"], "desktop")
        run.assert_not_called()

    def test_existing_firmware_entry_is_not_duplicated(self):
        entry = r"Boot0000* Linux Boot Manager HD(1,GPT,test-partuuid,0,1)/\EFI\systemd\systemd-bootx64.efi"
        with patch.object(transaction.subprocess, "check_output", side_effect=["test-partuuid\n", entry]), patch.object(transaction, "run_cmd") as run:
            transaction._ensure_firmware_entry("/dev/test")
        run.assert_not_called()

    def test_failed_build_cleanup_never_publishes_boot(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            build, top = root / "build", root / "top"
            build.mkdir()
            with patch.object(cleanup, "Path", side_effect=lambda p: build if p == "/mnt/build" else top), patch.object(cleanup, "run_cmd"), patch.object(cleanup, "boot_transaction") as publish:
                cleanup.z_cleanup(success=False, boot_disk="/dev/test")
            publish.assert_not_called()

    def test_failed_unmount_never_deletes_mountpoint_contents(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as temporary:
            esp = Path(temporary) / "esp"
            esp.mkdir()
            sentinel = esp / "working-kernel"
            sentinel.write_bytes(b"keep")
            with patch.object(transaction.tempfile, "mkdtemp", return_value=str(esp)), patch.object(transaction, "boot_files_transaction", return_value=nullcontext()), patch.object(transaction, "_ensure_firmware_entry"), patch.object(transaction, "run_cmd", side_effect=[SimpleNamespace(returncode=0), SimpleNamespace(returncode=1)]), self.assertLogs(transaction.__name__, level="ERROR"):
                with transaction.boot_transaction(Path(temporary), "/dev/test"):
                    pass
            self.assertEqual(sentinel.read_bytes(), b"keep")

    def test_promotion_rename_failure_restores_original_root(self):
        import shutil
        with tempfile.TemporaryDirectory() as temporary:
            top = Path(temporary)
            for name, value in (("@clean", "old"), ("@build", "new")):
                path = top / name
                path.mkdir()
                (path / "version").write_text(value)
            def command(text, **kwargs):
                parts = text.split()
                if parts[:3] == ["btrfs", "subvolume", "snapshot"]:
                    shutil.copytree(parts[3], parts[4])
                elif parts[0] == "mv":
                    if parts[1].endswith("@clean.next"):
                        raise SystemExit(1)
                    Path(parts[1]).rename(parts[2])
            with patch.object(cleanup, "run_cmd", side_effect=command):
                with self.assertRaises(SystemExit):
                    cleanup._promote_build_to_clean(top)
                cleanup._restore_clean(top)
            self.assertEqual((top / "@clean/version").read_text(), "old")


if __name__ == "__main__":
    unittest.main()
