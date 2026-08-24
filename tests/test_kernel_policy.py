import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import step.kernel_policy as kernel_policy


class KernelPolicyTests(unittest.TestCase):
    def test_policy_state_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            state_path = Path(temporary) / "state"
            state = kernel_policy.PolicyState(
                policy="pinned",
                hostname="macbook",
                active_id="active",
                active_version="6.1-cachyos-lts",
                pinned_id="active",
                pinned_version="6.1-cachyos-lts",
                retained_id="fallback",
                retained_version="6.0-cachyos-lts",
            )
            state_path.write_text(state.as_text())

            loaded = kernel_policy.PolicyState.from_file(state_path)

            self.assertEqual(loaded.policy, "pinned")
            self.assertEqual(loaded.active_id, "active")
            self.assertEqual(loaded.retained_version, "6.0-cachyos-lts")

    def test_artifact_capture_uses_linux_package_name_and_omits_headers(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            build_root = root / "build"
            module_dir = build_root / "usr/lib/modules/6.1-cachyos-lts"
            (module_dir / "kernel").mkdir(parents=True)
            (module_dir / "build").mkdir()
            (module_dir / "source").mkdir()
            (module_dir / "kernel/test.ko").write_bytes(b"module")
            (module_dir / "modules.dep").write_text("")

            boot_dir = build_root / "boot"
            boot_dir.mkdir(parents=True)
            (boot_dir / "vmlinuz-linux-cachyos-lts").write_bytes(b"kernel")
            (boot_dir / "initramfs-linux-cachyos-lts.img").write_bytes(b"initramfs")

            with patch.object(kernel_policy, "BUILD_ROOT", build_root), \
                patch.object(kernel_policy, "POLICY_ROOT", root / "policy"), \
                patch.object(kernel_policy, "ARTIFACT_ROOT", root / "policy/artifacts"), \
                patch.object(kernel_policy, "STATE_PATH", root / "policy/state"), \
                patch.object(kernel_policy, "STAGING_ROOT", root / "policy/staging"):
                artifact = kernel_policy._capture_artifact(
                    build_root,
                    boot_dir,
                    "linux-cachyos-lts",
                    None,
                )

            self.assertEqual(artifact.version, "6.1-cachyos-lts")
            self.assertTrue((artifact.path / "vmlinuz").is_file())
            self.assertTrue((artifact.path / "modules/6.1-cachyos-lts/kernel/test.ko").is_file())
            self.assertFalse((artifact.path / "modules/6.1-cachyos-lts/build").exists())
            self.assertFalse((artifact.path / "modules/6.1-cachyos-lts/source").exists())

    def test_replacing_modules_preserves_installed_headers(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            build_root = root / "build"
            version = "6.1-cachyos-lts"
            source = root / "artifact/modules" / version
            destination = build_root / "usr/lib/modules" / version

            (source / "kernel").mkdir(parents=True)
            (source / "kernel/fallback.ko").write_bytes(b"fallback")
            (source / "modules.dep").write_text("fallback")
            (destination / "kernel").mkdir(parents=True)
            (destination / "kernel/candidate.ko").write_bytes(b"candidate")
            (destination / "build").mkdir()
            (destination / "build/header").write_text("headers")

            artifact = kernel_policy.KernelArtifact(
                "fallback-id",
                version,
                root / "artifact",
            )
            with patch.object(kernel_policy, "BUILD_ROOT", build_root):
                kernel_policy._install_artifact_modules(
                    artifact,
                    "linux-cachyos-lts",
                    replace=True,
                )

            self.assertTrue((destination / "kernel/fallback.ko").is_file())
            self.assertFalse((destination / "kernel/candidate.ko").exists())
            self.assertEqual((destination / "build/header").read_text(), "headers")

    def test_generated_boot_scripts_have_valid_shell_syntax(self) -> None:
        scripts = (
            kernel_policy._health_script(),
            kernel_policy._commit_script(),
            kernel_policy._status_script(),
            kernel_policy._bad_script(),
        )
        for script in scripts:
            result = subprocess.run(
                ["bash", "-n"],
                input=script,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("macsmc-battery", kernel_policy._health_script())


if __name__ == "__main__":
    unittest.main()
