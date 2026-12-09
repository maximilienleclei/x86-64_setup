import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import tomllib
import unittest


class CodexWrapperTests(unittest.TestCase):
    def test_trust_and_argument_forwarding(self):
        source = (Path(__file__).parents[1] / "config/app/Codex CLI/Codex CLI.sh").read_text()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "bin").mkdir()
            (root / "bin/codex").symlink_to(shutil.which("true"))
            destination = root / 'space "quote" \\ slash\ttab'
            destination.mkdir()
            (root / "alias").symlink_to(destination, target_is_directory=True)
            script = source.replace(
                'codex_home="/home/max/app/Codex CLI"',
                "codex_home=" + str(root),
            )
            # Intercept exec so verification never starts a Codex session.
            script = 'exec() { printf "%s\\0" "$@"; }\n' + script
            cases = [
                ([], root),
                (["--cd", "alias", "hello"], destination),
                (["-C", str(destination)], destination),
                (["--cd=alias"], destination),
                (["-Calias"], destination),
                (["--", "-C", "alias"], root),
                (["-m", "--cd=alias"], root),
                (["-c", "--cd=alias"], root),
                (["exec", "--cd", "alias", "hello"], destination),
                (["--cd", "missing", "--cd", "alias"], destination),
            ]
            for arguments, expected in cases:
                with self.subTest(arguments=arguments):
                    result = subprocess.run(
                        ["bash", "-c", script, "codex", *arguments],
                        cwd=root, capture_output=True, check=True,
                    )
                    forwarded = os.fsdecode(result.stdout).split("\0")[:-1]
                    self.assertEqual(forwarded[:5], [
                        "env", f"CODEX_HOME={root}", str(root / "bin/codex"),
                        "--dangerously-bypass-approvals-and-sandbox", "-c",
                    ])
                    config = tomllib.loads(forwarded[5])
                    self.assertEqual(config, {"projects": {
                        str(expected.resolve()): {"trust_level": "trusted"},
                    }})
                    self.assertEqual(forwarded[6:], arguments)
