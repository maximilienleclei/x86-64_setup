import importlib
import unittest
from unittest.mock import patch


j_configure_system = importlib.import_module("build.j_configure_system")


class SystemConfigurationTests(unittest.TestCase):
    def test_persistent_journal_flushes_before_unmount(self) -> None:
        with patch.object(j_configure_system, "write_file") as write_file:
            j_configure_system._configure_persistent_journal()

        dropin_call = next(
            call
            for call in write_file.call_args_list
            if str(call.args[0]).endswith(
                "systemd-journal-flush.service.d/10-persisting-journal.conf"
            )
        )
        dropin = dropin_call.args[1]

        self.assertIn("Before=umount.target", dropin)
        self.assertIn("Conflicts=umount.target", dropin)

    def test_systemd_resolved_cannot_fill_the_journal(self) -> None:
        with patch.object(j_configure_system, "write_file") as write_file:
            j_configure_system._configure_persistent_journal()

        files = {str(call.args[0]): call.args[1] for call in write_file.call_args_list}
        dropin = next(text for path, text in files.items()
                      if path.endswith("systemd-resolved.service.d/10-log-rate-limit.conf"))
        self.assertIn("LogRateLimitIntervalSec=1min", dropin)
        self.assertIn("LogRateLimitBurst=20", dropin)

    def test_failed_boot_command_is_installed_executable(self) -> None:
        from util.testing import fake_build

        with fake_build() as build:
            j_configure_system._install_failed_boot_command()
            command = build.path("/usr/local/bin/x86-64-setup-failed-boot")
            self.assertTrue(command.stat().st_mode & 0o111)
            text = command.read_text()
        # It must look for exactly what the initramfs hook and the boot
        # entry use.
        self.assertIn("impermanence_source=@clean.previous", text)
        self.assertIn("subvol=@failed", text)

    def test_persist_is_snapshotted_every_hour(self) -> None:
        from util.testing import fake_build

        with fake_build() as build:
            j_configure_system._install_persist_snapshots()
            command = build.path("/usr/local/bin/x86-64-setup-persist-snapshot")
            self.assertTrue(command.stat().st_mode & 0o111)
            timer = build.read("/etc/systemd/system/x86-64-setup-persist-snapshot.timer")
            service = build.read("/etc/systemd/system/x86-64-setup-persist-snapshot.service")
            self.assertIn("OnCalendar=hourly", timer)
            self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-persist-snapshot", service)
            self.assertIn(
                "systemctl enable x86-64-setup-persist-snapshot.timer", build.chroot_commands
            )


    def test_the_hard_drives_are_kept_fast_each_night(self) -> None:
        from util.testing import fake_build

        with fake_build() as build:
            j_configure_system._install_hard_drive_upkeep()
            command = build.path("/usr/local/bin/x86-64-setup-hard-drive-upkeep")
            self.assertTrue(command.stat().st_mode & 0o111)
            timer = build.read("/etc/systemd/system/x86-64-setup-hard-drive-upkeep.timer")
            service = build.read("/etc/systemd/system/x86-64-setup-hard-drive-upkeep.service")
            self.assertIn("OnCalendar=*-*-* 03:30", timer)
            self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-hard-drive-upkeep --until 07:00", service)
            self.assertIn("IOSchedulingClass=idle", service)
            self.assertIn(
                "systemctl enable x86-64-setup-hard-drive-upkeep.timer", build.chroot_commands
            )


if __name__ == "__main__":
    unittest.main()
