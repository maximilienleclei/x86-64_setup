import importlib
import unittest
from unittest.mock import patch


j_configure_system = importlib.import_module("step.j_configure_system")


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


if __name__ == "__main__":
    unittest.main()
