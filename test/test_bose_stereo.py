"""Check that the Bose-only policy preserves playback and other microphones."""

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class BoseStereoTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("lua"), "lua is not installed")
    def test_policy_selects_stereo_and_blocks_only_bose_capture(self) -> None:
        subprocess.run(
            [
                "lua",
                str(ROOT / "test/fixtures/bose_stereo.lua"),
                str(ROOT / "config/home/all/.local/share/wireplumber/scripts/bose-stereo.lua"),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
