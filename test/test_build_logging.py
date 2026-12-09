import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import util.build_logging as build_logging
from util.build_logging import BuildLogManager, run_logged_command


class BuildLoggingTests(unittest.TestCase):
    def test_logged_command_returns_combined_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            with patch.dict(os.environ, {"X86_64_SETUP_LOG_DIR": temporary}):
                manager = BuildLogManager("install")
                with patch.object(build_logging, "_manager", manager):
                    try:
                        result = run_logged_command("printf 'first\\nsecond\\n'")
                    finally:
                        manager.close()

        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "first\nsecond\n")

    def test_external_live_transcript_continues_after_target_copy(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            usb_logs = root / "usb" / "logs"
            target_logs = root / "target" / "var/log/boot/arch-setup"
            logger = logging.getLogger("build-logging-test")

            with patch.dict(os.environ, {"X86_64_SETUP_LOG_DIR": str(usb_logs)}):
                manager = BuildLogManager("install")
                try:
                    logger.warning("before target mount")
                    persisted = manager.promote_to_persisted(target_logs)
                    logger.warning("after target mount")
                finally:
                    manager.close()

            self.assertIsNotNone(persisted)
            usb_transcript = next(usb_logs.glob("x86-64-setup-install-*.log"))
            target_transcript = next(target_logs.glob("x86-64-setup-install-*.log"))
            self.assertIn("before target mount", usb_transcript.read_text())
            self.assertIn("after target mount", usb_transcript.read_text())
            self.assertIn("before target mount", target_transcript.read_text())
            self.assertIn("after target mount", target_transcript.read_text())


if __name__ == "__main__":
    unittest.main()
