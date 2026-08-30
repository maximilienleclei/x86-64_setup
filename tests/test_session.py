import importlib
import unittest
from unittest.mock import patch


session = importlib.import_module("step.o_configure_session")


class SessionConfigurationTests(unittest.TestCase):
    def test_disables_idle_screen_locking(self) -> None:
        with patch.object(session, "chroot") as chroot:
            session._disable_idle_screen_lock("max")

        chroot.assert_called_once_with(
            "sudo -u max kwriteconfig6 --file kscreenlockerrc "
            "--group Daemon --key Autolock false"
        )


if __name__ == "__main__":
    unittest.main()
