import importlib
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from unittest.mock import patch

from util import boot_transaction as transaction
from util.shell import CommandError

mounts = importlib.import_module("build.b_create_mount_subvolumes")
core = importlib.import_module("build.d_setup_os_core")
cleanup = importlib.import_module("build.z_cleanup")
bootloader = importlib.import_module("build.f_setup_bootloader")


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

    def add_eac_entry(self):
        (self.build / "boot/vmlinuz-eac").write_bytes(b"eac-kernel")
        (self.build / "boot/initramfs-eac.img").write_bytes(b"eac-initramfs")
        (self.build / "boot/loader/entries/arch-eac.conf").write_text(
            "title EAC\nlinux /vmlinuz-eac\ninitrd /initramfs-eac.img\noptions rw\n")
        (self.build / "usr/lib/modules/test-version/vmlinuz").write_bytes(b"new-kernel")
        module = self.build / "usr/lib/modules/eac-version"
        module.mkdir()
        (module / "vmlinuz").write_bytes(b"eac-kernel")
        transaction.subprocess.check_output.side_effect = lambda args, **kw: (
            f"Kernel: {'eac' if 'eac' in args[-1] else 'test'}-version\n" if "-a" in args else
            "hooks/encrypt\nhooks/impermanence\nhooks/bootlog\n")

    def test_the_signed_loader_is_published_when_the_build_has_one(self):
        (self.build / "usr/lib/systemd/boot/efi/systemd-bootx64.efi.signed").write_bytes(b"signed")
        with self.publish():
            pass
        for loader in ("EFI/BOOT/BOOTX64.EFI", "EFI/systemd/systemd-bootx64.efi"):
            self.assertEqual((self.esp / loader).read_bytes(), b"signed")

    def test_the_eac_entry_comes_and_goes_with_its_images(self):
        self.add_eac_entry()
        with self.publish():
            pass
        self.assertEqual((self.esp / "vmlinuz-eac").read_bytes(), b"eac-kernel")
        self.assertTrue((self.esp / "loader/entries/arch-eac.conf").is_file())
        # The next build has no EAC kernel
        for name in ("vmlinuz-eac", "initramfs-eac.img", "loader/entries/arch-eac.conf"):
            (self.build / "boot" / name).unlink()
        with self.publish():
            pass
        self.assertFalse([name for name in self.contents(self.esp) if "eac" in name])
        self.assertEqual((self.esp / "vmlinuz-test").read_bytes(), b"new-kernel")

    def test_a_broken_eac_entry_never_changes_esp(self):
        self.add_eac_entry()
        (self.build / "boot/initramfs-eac.img").unlink()
        with self.assertRaisesRegex(RuntimeError, "Missing or empty"):
            with self.publish():
                pass
        self.assertEqual(self.contents(self.esp), self.original)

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
        with patch.object(core, "copy_package_configs"), patch.object(core, "run_cmd") as run:
            core.d_setup_os_core(["linux"], "desktop")
        self.assertFalse(any("rm -rf" in call.args[0] for call in run.call_args_list))

    def test_snapshot_failure_leaves_working_clean_in_place(self):
        with patch.object(cleanup, "run_cmd", side_effect=CommandError("btrfs", 1)) as run:
            with self.assertRaises(CommandError):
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
            with patch.object(cleanup, "Path", side_effect=lambda p: build if p == "/mnt/build" else top), patch.object(cleanup, "run_cmd"), patch.object(cleanup, "mounts_under", return_value=[]), patch.object(cleanup, "boot_transaction") as publish:
                cleanup.z_cleanup(success=False, boot_disk="/dev/test")
            publish.assert_not_called()

    def test_cleanup_never_deletes_through_a_remaining_mount(self):
        # 2026-12-01: `umount -R /mnt/build` failed, `rm -r /mnt/build` then
        # went through the persisted directories' bind mounts.
        with patch.object(cleanup, "run_cmd") as run, patch.object(
            cleanup, "mounts_under", return_value=["/mnt/build/home/max/cloud"]
        ):
            with self.assertRaisesRegex(RuntimeError, "nothing deleted"):
                cleanup.z_cleanup(success=False, boot_disk="/dev/test")
        commands = [call.args[0] for call in run.call_args_list]
        self.assertFalse([c for c in commands if c.startswith(("rm", "btrfs"))], commands)

    def test_cleanup_never_deletes_recursively(self):
        source = Path(cleanup.__file__).read_text() + Path(mounts.__file__).read_text()
        self.assertNotIn("rm -r", source)

    def test_build_refuses_to_start_over_a_remaining_mount(self):
        with patch.object(mounts, "run_cmd") as run, patch.object(
            mounts, "mounts_under", return_value=["/mnt/build/persist"]
        ):
            with self.assertRaisesRegex(RuntimeError, "reboot first"):
                mounts.b_create_mount_subvolumes("/dev/test", mode="update")
        run.assert_not_called()

    def test_mounts_under_reads_the_kernel_mount_table(self):
        from util.shell import mounts_under
        with tempfile.TemporaryDirectory() as temporary:
            table = Path(temporary) / "mountinfo"
            table.write_text(
                "22 1 0:21 / / rw - btrfs /dev/mapper/root rw\n"
                "30 22 0:21 /@build /mnt/build rw - btrfs /dev/mapper/root rw\n"
                "31 30 0:21 /@persist/x /mnt/build/home/max/a\\040b rw - btrfs /dev/mapper/root rw\n"
                "32 22 0:21 / /mnt/buildx rw - btrfs /dev/mapper/root rw\n"
            )
            self.assertEqual(
                mounts_under(Path("/mnt/build"), table),
                ["/mnt/build", "/mnt/build/home/max/a b"],
            )
            self.assertEqual(mounts_under(Path("/mnt/elsewhere"), table), [])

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


OLD_ENTRY = (
    "title   Arch\n"
    "linux   /vmlinuz-linux\n"
    "initrd  /amd-ucode.img\n"
    "initrd  /initramfs-linux.img\n"
    "options cryptdevice=UUID=x:root root=/dev/mapper/root rootflags=subvol=@ rw\n"
    "sort-key arch-1-current\n"
)


class PreviousBuildEntryTests(unittest.TestCase):
    """The second boot menu entry, "Arch (previous build)"."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.build, self.esp, self.backup = root / "build", root / "esp", root / "backup"
        for relative, content in {
            "boot/vmlinuz-linux": b"new-kernel",
            "boot/amd-ucode.img": b"new-microcode",
            "boot/initramfs-linux.img": b"new-initramfs",
            "boot/loader/entries/arch.conf": OLD_ENTRY.encode(),
            "boot/loader/loader.conf": b"default arch.conf\n",
            "usr/lib/modules/new-version/vmlinuz": b"new-kernel",
            "usr/lib/systemd/boot/efi/systemd-bootx64.efi": b"new-loader",
        }.items():
            target = self.build / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        # The ESP of the running system: same file names, older contents.
        for relative, content in {
            "vmlinuz-linux": b"old-kernel",
            "amd-ucode.img": b"old-microcode",
            "initramfs-linux.img": b"old-initramfs",
            "loader/entries/arch.conf": OLD_ENTRY.encode(),
            "loader/loader.conf": b"default arch.conf\n",
        }.items():
            target = self.esp / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        self.addCleanup(patch.stopall)
        patch.object(transaction.os, "sync").start()
        patch.object(transaction.subprocess, "check_output", side_effect=lambda args, **kw:
                     "Kernel: new-version\n" if "-a" in args else
                     "hooks/encrypt\nhooks/impermanence\nhooks/bootlog\n").start()

    def contents(self, root):
        return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    def publish(self, **options):
        return transaction.boot_files_transaction(self.build, self.esp, self.backup, **options)

    def add_older_previous_build(self):
        (self.esp / "arch-previous").mkdir()
        (self.esp / "arch-previous/vmlinuz-linux").write_bytes(b"older-kernel")
        (self.esp / "arch-previous/vmlinuz-gone").write_bytes(b"older-other-kernel")
        (self.esp / "loader/entries/arch-previous.conf").write_text("older entry\n")

    def test_entry_text_keeps_kernel_and_options_and_selects_the_previous_image(self):
        text = transaction.previous_entry_text(OLD_ENTRY)
        self.assertEqual(text.splitlines(), [
            "title   Arch (previous build)",
            "linux   /arch-previous/vmlinuz-linux",
            "initrd  /arch-previous/amd-ucode.img",
            "initrd  /arch-previous/initramfs-linux.img",
            "options cryptdevice=UUID=x:root root=/dev/mapper/root rootflags=subvol=@ rw "
            "impermanence_source=@clean.previous",
            "sort-key arch-2-previous",
        ])

    def test_current_build_sorts_above_the_previous_build(self):
        # systemd-boot orders entries by ascending sort-key.
        self.assertLess(transaction.SORT_KEY, transaction.PREVIOUS_SORT_KEY)
        self.assertIn(f"sort-key {transaction.SORT_KEY}\n", OLD_ENTRY)

    def test_rotation_keeps_the_replaced_build_bootable(self):
        self.add_older_previous_build()
        with self.publish(rotate_previous=True):
            pass
        files = self.contents(self.esp)
        # The new build is the main entry ...
        self.assertEqual(files["vmlinuz-linux"], b"new-kernel")
        self.assertEqual(files["initramfs-linux.img"], b"new-initramfs")
        self.assertEqual(files["loader/loader.conf"], b"default arch.conf\n")
        # ... and the build it replaced is complete under /arch-previous.
        self.assertEqual(files["arch-previous/vmlinuz-linux"], b"old-kernel")
        self.assertEqual(files["arch-previous/amd-ucode.img"], b"old-microcode")
        self.assertEqual(files["arch-previous/initramfs-linux.img"], b"old-initramfs")
        self.assertNotIn("arch-previous/vmlinuz-gone", files)
        self.assertEqual(
            files["loader/entries/arch-previous.conf"].decode(),
            transaction.previous_entry_text(OLD_ENTRY),
        )
        self.assertEqual(
            sorted(p.name for p in (self.esp / "loader/entries").iterdir()),
            ["arch-previous.conf", "arch.conf"],
        )
        self.assertFalse(self.backup.exists())

    def test_failure_after_rotation_restores_the_whole_esp(self):
        self.add_older_previous_build()
        original = self.contents(self.esp)
        with self.assertRaisesRegex(RuntimeError, "promotion failed"):
            with self.publish(rotate_previous=True):
                raise RuntimeError("promotion failed")
        self.assertEqual(self.contents(self.esp), original)

    def test_without_rotation_an_existing_previous_build_is_untouched(self):
        self.add_older_previous_build()
        with self.publish(keep_previous=True):
            pass
        files = self.contents(self.esp)
        self.assertEqual(files["vmlinuz-linux"], b"new-kernel")
        self.assertEqual(files["arch-previous/vmlinuz-linux"], b"older-kernel")
        self.assertEqual(files["loader/entries/arch-previous.conf"], b"older entry\n")

    def test_previous_entry_without_an_image_is_removed(self):
        self.add_older_previous_build()
        with self.publish():
            pass
        files = self.contents(self.esp)
        self.assertNotIn("loader/entries/arch-previous.conf", files)
        self.assertFalse((self.esp / "arch-previous").exists())

    def test_missing_previous_image_stops_before_the_new_build_is_published(self):
        (self.esp / "initramfs-linux.img").unlink()
        original = self.contents(self.esp)
        with self.assertRaisesRegex(RuntimeError, "Previous boot image is missing"):
            with self.publish(rotate_previous=True):
                pass
        self.assertEqual(self.contents(self.esp), original)

    def test_free_space_check_counts_the_previous_build(self):
        new_size = sum(len(c) for n, c in self.contents(self.build / "boot").items())
        old_size = len(b"old-kernel") + len(b"old-microcode") + len(b"old-initramfs")
        margin = 4 * 1024 * 1024
        with patch.object(transaction.shutil, "disk_usage") as usage:
            usage.return_value.free = new_size + margin + old_size - 1
            with self.assertRaisesRegex(RuntimeError, "Insufficient"):
                with self.publish(rotate_previous=True):
                    pass
            usage.return_value.free = new_size + margin
            with self.publish(keep_previous=True):
                pass

    def test_bootloader_step_writes_the_sort_key(self):
        captured = {}
        with patch.object(bootloader, "run_cmd"), patch(
            "builtins.open", unittest.mock.mock_open(read_data="uuid\n")
        ), patch.object(bootloader, "BUILD_ROOT", self.build), patch.object(
            bootloader, "write_file",
            side_effect=lambda path, text, **kw: captured.update(text=text),
        ), patch.object(bootloader, "build_path", side_effect=lambda p: self.build / p.lstrip("/")):
            bootloader._create_boot_entry("/dev/test", "linux")
        lines = captured["text"].splitlines()
        self.assertEqual(lines[0], "title   Arch")
        self.assertEqual(lines[-1], f"sort-key {transaction.SORT_KEY}")
        self.assertNotIn("impermanence_source", captured["text"])


class FakeBtrfs:
    """Top-level directory in which plain directories stand in for subvolumes."""

    def __init__(self, top: Path, fail_on: str | None = None):
        self.top = top
        self.fail_on = fail_on
        self.commands: list[str] = []

    def add(self, name: str, version: str) -> None:
        (self.top / name).mkdir()
        (self.top / name / "version").write_text(version)

    def versions(self) -> dict[str, str]:
        return {p.name: (p / "version").read_text()
                for p in sorted(self.top.iterdir()) if (p / "version").exists()}

    def run(self, text: str, **kwargs):
        import shutil
        self.commands.append(text)
        if self.fail_on and self.fail_on in text:
            raise CommandError(text, 1)
        parts = text.split()
        if parts[:3] == ["btrfs", "subvolume", "snapshot"]:
            shutil.copytree(parts[3], parts[4])
        elif parts[:3] == ["btrfs", "subvolume", "delete"]:
            shutil.rmtree(parts[-1])
        elif parts[0] == "mv":
            Path(parts[1]).rename(parts[2])


class PromotionTests(unittest.TestCase):
    """build/z_cleanup.py: @build -> @clean; the replaced image afterwards."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.top = Path(self.temporary.name)
        self.btrfs = FakeBtrfs(self.top)
        self.btrfs.add("@build", "v3")
        self.btrfs.add("@clean", "v2")
        self.btrfs.add("@clean.previous", "v1")
        patcher = patch.object(cleanup, "run_cmd", side_effect=self.btrfs.run)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_until_the_commit_the_replaced_image_is_clean_old(self):
        cleanup._promote_build_to_clean(self.top)
        self.assertEqual(self.btrfs.versions(), {
            "@build": "v3", "@clean": "v3", "@clean.old": "v2", "@clean.previous": "v1",
        })

    def test_any_failed_step_restores_the_original_images(self):
        before = self.btrfs.versions()
        for failing in ("snapshot", f"mv {self.top}/@clean ", f"mv {self.top}/@clean.next"):
            with self.subTest(failing=failing):
                self.btrfs.fail_on = failing
                with self.assertRaises(CommandError):
                    cleanup._promote_build_to_clean(self.top)
                self.btrfs.fail_on = None
                cleanup._restore_clean(self.top)
                self.assertEqual(self.btrfs.versions(), before)

    def test_failure_after_promotion_restores_the_original_images(self):
        before = self.btrfs.versions()
        cleanup._promote_build_to_clean(self.top)
        cleanup._restore_clean(self.top)
        self.assertEqual(self.btrfs.versions(), before)

    def test_rotation_makes_the_replaced_image_the_previous_build(self):
        self.btrfs.add("@failed", "broken")
        cleanup._promote_build_to_clean(self.top)
        cleanup._retire_replaced_image(self.top, rotate=True)
        self.assertEqual(self.btrfs.versions(), {
            "@build": "v3", "@clean": "v3", "@clean.previous": "v2",
        })
        # The older previous build is renamed away before the new one takes
        # its name, and deleted last.
        renames = [c for c in self.btrfs.commands if c.startswith("mv ") and "previous" in c]
        self.assertEqual(renames, [
            f"mv {self.top}/@clean.previous {self.top}/@clean.previous.old",
            f"mv {self.top}/@clean.old {self.top}/@clean.previous",
        ])

    def test_first_rotation_without_an_older_previous_build(self):
        import shutil
        shutil.rmtree(self.top / "@clean.previous")
        cleanup._promote_build_to_clean(self.top)
        cleanup._retire_replaced_image(self.top, rotate=True)
        self.assertEqual(self.btrfs.versions(), {
            "@build": "v3", "@clean": "v3", "@clean.previous": "v2",
        })

    def test_without_rotation_the_previous_build_and_failed_root_are_kept(self):
        self.btrfs.add("@failed", "broken")
        cleanup._promote_build_to_clean(self.top)
        cleanup._retire_replaced_image(self.top, rotate=False)
        self.assertEqual(self.btrfs.versions(), {
            "@build": "v3", "@clean": "v3", "@clean.previous": "v1", "@failed": "broken",
        })

    def test_next_update_finishes_an_interrupted_rotation(self):
        # Crash after "@clean.previous -> @clean.previous.old", before
        # "@clean.old -> @clean.previous".
        import shutil
        shutil.rmtree(self.top / "@build")
        (self.top / "@clean").rename(self.top / "@clean.old")
        (self.top / "@clean.previous").rename(self.top / "@clean.previous.old")
        self.btrfs.add("@clean", "v3")
        def run(text, **kwargs):
            if text.startswith("btrfs subvolume create"):
                Path(text.split()[-1]).mkdir()
            else:
                self.btrfs.run(text)
        with patch.object(mounts, "run_cmd", side_effect=run):
            mounts._prepare_rebuild_subvolumes(str(self.top))
        self.assertEqual(self.btrfs.versions(), {"@clean": "v3", "@clean.previous": "v2"})


class RotationDecisionTests(unittest.TestCase):
    """Which image the "previous build" entry may point to."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.top = Path(self.temporary.name)
        hook = self.top / "@clean/usr/lib/initcpio/hooks/impermanence"
        hook.parent.mkdir(parents=True)
        hook.write_text("... impermanence_source=* ...\n")
        (self.top / "@").mkdir()
        self.hook = hook

    def decide(self, clean_uuid, root_parent_uuid) -> bool:
        fields = {
            (self.top / "@clean", "UUID"): clean_uuid,
            (self.top / "@", "Parent UUID"): root_parent_uuid,
        }
        with patch.object(cleanup, "_subvolume_field",
                          side_effect=lambda path, field: fields.get((path, field))):
            return cleanup._clean_is_the_running_image(self.top)

    def test_image_the_system_was_booted_from_becomes_the_previous_build(self):
        self.assertTrue(self.decide("uuid-a", "uuid-a"))

    def test_image_that_was_never_booted_does_not(self):
        # Two updates without a reboot, or running from the previous build
        # after the current one failed: the root is a snapshot of another image.
        self.assertFalse(self.decide("uuid-b", "uuid-a"))

    def test_unknown_uuids_do_not(self):
        self.assertFalse(self.decide(None, None))
        self.assertFalse(self.decide("uuid-a", None))

    def test_image_whose_initramfs_cannot_select_a_source_does_not(self):
        self.hook.write_text("old hook without the parameter\n")
        self.assertFalse(self.decide("uuid-a", "uuid-a"))

    def test_fresh_disk_does_not(self):
        import shutil
        shutil.rmtree(self.top / "@")
        self.assertFalse(self.decide("uuid-a", "uuid-a"))

    def test_subvolume_field_parses_btrfs_output(self):
        from types import SimpleNamespace
        output = (
            "@\n\tName: \t\t\t@\n\tUUID: \t\t\tc92b41e4\n"
            "\tParent UUID: \t\t3f8fabee\n\tReceived UUID: \t\t-\n"
        )
        with patch.object(cleanup.subprocess, "run",
                          return_value=SimpleNamespace(returncode=0, stdout=output)):
            self.assertEqual(cleanup._subvolume_field(Path("/x"), "UUID"), "c92b41e4")
            self.assertEqual(cleanup._subvolume_field(Path("/x"), "Parent UUID"), "3f8fabee")
        with patch.object(cleanup.subprocess, "run",
                          return_value=SimpleNamespace(returncode=1, stdout="")):
            self.assertIsNone(cleanup._subvolume_field(Path("/x"), "UUID"))


class CleanupFlowTests(unittest.TestCase):
    """z_cleanup end to end, with fake Btrfs commands and a fake ESP step."""

    def run_cleanup(self, *, running_clean: bool, fail_publication: bool = False,
                    install: bool = False, failed_root: bool = False):
        from contextlib import contextmanager
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        top = Path(temporary.name) / "top"
        top.mkdir()
        btrfs = FakeBtrfs(top)
        btrfs.add("@build", "v3")
        if not install:
            btrfs.add("@clean", "v2")
            btrfs.add("@clean.previous", "v1")
            btrfs.add("@", "running")
        if failed_root:
            btrfs.add("@failed", "broken")
        seen = {}

        @contextmanager
        def fake_transaction(btrfs_root, disk, rotate_previous=False):
            seen["rotate_previous"] = rotate_previous
            yield
            if fail_publication:
                raise RuntimeError("EFI write failed")

        real_path = cleanup.Path
        with patch.object(cleanup, "Path", side_effect=lambda p: top if p == "/mnt/btrfs_root" else real_path(p)), \
             patch.object(cleanup.util.shell, "BUILD_ROOT", Path(temporary.name) / "no-build"), \
             patch.object(cleanup, "run_cmd", side_effect=btrfs.run), \
             patch.object(cleanup, "boot_transaction", side_effect=fake_transaction), \
             patch.object(cleanup, "_clean_is_the_running_image", return_value=running_clean):
            try:
                if install:
                    cleanup.z_cleanup("/dev/test", success=True)
                else:
                    cleanup.z_cleanup(success=True, boot_disk="/dev/test")
            except RuntimeError as error:
                seen["error"] = str(error)
        # `rm -r /mnt/btrfs_root` is only recorded by the fake.
        return btrfs.versions(), seen

    def test_normal_update_rotates_and_drops_the_oldest_image(self):
        versions, seen = self.run_cleanup(running_clean=True, failed_root=True)
        self.assertTrue(seen["rotate_previous"])
        self.assertEqual(versions, {"@": "running", "@clean": "v3", "@clean.previous": "v2"})

    def test_update_from_the_previous_build_keeps_it_and_the_failed_root(self):
        versions, seen = self.run_cleanup(running_clean=False, failed_root=True)
        self.assertFalse(seen["rotate_previous"])
        self.assertEqual(versions, {
            "@": "running", "@clean": "v3", "@clean.previous": "v1", "@failed": "broken",
        })

    def test_failed_publication_leaves_every_image_where_it_was(self):
        for running_clean in (True, False):
            with self.subTest(running_clean=running_clean):
                versions, seen = self.run_cleanup(
                    running_clean=running_clean, fail_publication=True)
                self.assertEqual(seen["error"], "EFI write failed")
                self.assertEqual(versions, {
                    "@": "running", "@build": "v3", "@clean": "v2", "@clean.previous": "v1",
                })

    def test_fresh_install_has_no_previous_build(self):
        versions, seen = self.run_cleanup(running_clean=True, install=True)
        self.assertFalse(seen["rotate_previous"])
        self.assertEqual(versions, {"@": "v3", "@clean": "v3"})


if __name__ == "__main__":
    unittest.main()
