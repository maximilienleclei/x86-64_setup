import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import step.kernel_policy as kernel_policy


class KernelPolicyTests(unittest.TestCase):
    def test_same_release_with_same_kernel_payload_allows_new_initramfs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifacts_root = root / "artifacts"
            state_path = root / "state"
            version = "6.1-cachyos-lts"

            def make_artifact(artifact_id: str, initramfs: bytes) -> kernel_policy.KernelArtifact:
                artifact_path = artifacts_root / artifact_id
                module_path = artifact_path / "modules" / version
                module_path.mkdir(parents=True)
                (artifact_path / "vmlinuz").write_bytes(b"same kernel image")
                (artifact_path / "initramfs.img").write_bytes(initramfs)
                (module_path / "vmlinuz").write_bytes(b"same kernel image")
                (module_path / "modules.dep").write_bytes(b"same module tree")
                (artifact_path / "metadata").write_text(
                    f"ARTIFACT_ID={artifact_id}\nVERSION={version}\n"
                )
                return kernel_policy.KernelArtifact(artifact_id, version, artifact_path)

            fallback = make_artifact("active", b"old initramfs")
            candidate = make_artifact("candidate", b"new initramfs")
            state_path.write_text(
                kernel_policy.PolicyState(
                    policy="latest",
                    hostname="desktop",
                    active_id=fallback.artifact_id,
                    active_version=fallback.version,
                ).as_text()
            )

            with patch.object(kernel_policy, "ARTIFACT_ROOT", artifacts_root), \
                patch.object(kernel_policy, "STATE_PATH", state_path), \
                patch.object(kernel_policy, "_capture_artifact", return_value=candidate), \
                patch.object(kernel_policy, "_install_artifact_modules"), \
                patch.object(kernel_policy, "_copy_artifact_to_esp"), \
                patch.object(kernel_policy, "_write_boot_entries"), \
                patch.object(kernel_policy, "_remove_stale_boot_entries"), \
                patch.object(kernel_policy, "_prune_artifacts"):
                kernel_policy.finalize_kernel_policy(
                    "disk",
                    "linux-cachyos-lts",
                    "desktop",
                    "normal",
                )

            updated = kernel_policy.PolicyState.from_file(state_path)
            self.assertEqual(updated.pending_id, candidate.artifact_id)
            self.assertEqual(updated.fallback_id, fallback.artifact_id)

    def test_same_release_update_refuses_to_remove_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifacts_root = root / "artifacts"
            state_path = root / "state"
            version = "6.1-cachyos-lts"

            def make_artifact(artifact_id: str) -> kernel_policy.KernelArtifact:
                artifact_path = artifacts_root / artifact_id
                artifact_path.mkdir(parents=True)
                (artifact_path / "vmlinuz").write_bytes(b"same kernel image")
                (artifact_path / "initramfs.img").write_bytes(b"initramfs")
                (artifact_path / "modules" / version).mkdir(parents=True)
                (artifact_path / "modules" / version / "vmlinuz").write_bytes(
                    b"same kernel image"
                )
                (artifact_path / "metadata").write_text(
                    f"ARTIFACT_ID={artifact_id}\nVERSION={version}\n"
                )
                return kernel_policy.KernelArtifact(artifact_id, version, artifact_path)

            fallback = make_artifact("active")
            candidate = make_artifact("candidate")
            (candidate.path / "vmlinuz").write_bytes(b"different kernel image")
            (candidate.path / "modules" / version / "vmlinuz").write_bytes(
                b"different kernel image"
            )
            state_path.write_text(
                kernel_policy.PolicyState(
                    policy="latest",
                    hostname="macbook",
                    active_id=fallback.artifact_id,
                    active_version=fallback.version,
                ).as_text()
            )

            with patch.object(kernel_policy, "ARTIFACT_ROOT", artifacts_root), \
                patch.object(kernel_policy, "STATE_PATH", state_path), \
                patch.object(kernel_policy, "_capture_artifact", return_value=candidate), \
                patch.object(kernel_policy, "_copy_artifact_to_esp"), \
                patch.object(kernel_policy, "_write_boot_entries"), \
                patch.object(kernel_policy, "_remove_stale_boot_entries"), \
                patch.object(kernel_policy, "_prune_artifacts"):
                with self.assertRaisesRegex(RuntimeError, "same-release kernel payload"):
                    kernel_policy.finalize_kernel_policy(
                        "disk",
                        "linux-cachyos-lts",
                        "macbook",
                        "normal",
                    )

            updated = kernel_policy.PolicyState.from_file(state_path)
            self.assertEqual(updated.active_id, fallback.artifact_id)
            self.assertEqual(updated.active_version, version)
            self.assertFalse(updated.last_result)
            self.assertFalse(updated.pending_id)
            self.assertFalse(updated.fallback_id)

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
            (module_dir / "vmlinuz").write_bytes(b"kernel")
            (module_dir / "modules.dep").write_text("")

            boot_dir = build_root / "boot"
            boot_dir.mkdir(parents=True)
            (boot_dir / "vmlinuz-linux-cachyos-lts").write_bytes(b"kernel")
            (boot_dir / "initramfs-linux-cachyos-lts.img").write_bytes(b"initramfs")

            with patch.object(kernel_policy, "BUILD_ROOT", build_root), \
                patch.object(kernel_policy, "POLICY_ROOT", root / "policy"), \
                patch.object(kernel_policy, "ARTIFACT_ROOT", root / "policy/artifacts"), \
                patch.object(kernel_policy, "STATE_PATH", root / "policy/state"):
                artifact = kernel_policy._capture_artifact(
                    build_root,
                    boot_dir,
                    "linux-cachyos-lts",
                )

            self.assertEqual(artifact.version, "6.1-cachyos-lts")
            self.assertTrue((artifact.path / "vmlinuz").is_file())
            self.assertTrue((artifact.path / "modules/6.1-cachyos-lts/kernel/test.ko").is_file())
            self.assertFalse((artifact.path / "modules/6.1-cachyos-lts/build").exists())
            self.assertFalse((artifact.path / "modules/6.1-cachyos-lts/source").exists())

    def test_artifact_capture_rejects_mismatched_kernel_tree(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            build_root = root / "build"
            module_dir = build_root / "usr/lib/modules/6.1-cachyos-lts"
            (module_dir / "kernel").mkdir(parents=True)
            (module_dir / "vmlinuz").write_bytes(b"module-tree kernel")
            (module_dir / "modules.dep").write_text("")

            boot_dir = build_root / "boot"
            boot_dir.mkdir(parents=True)
            (boot_dir / "vmlinuz-linux-cachyos-lts").write_bytes(b"boot kernel")
            (boot_dir / "initramfs-linux-cachyos-lts.img").write_bytes(b"initramfs")

            with self.assertRaisesRegex(RuntimeError, "does not match module-tree image"):
                kernel_policy._capture_artifact(
                    build_root,
                    boot_dir,
                    "linux-cachyos-lts",
                )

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
        self.assertIn("modify_code_direct", kernel_policy._health_script())


if __name__ == "__main__":
    unittest.main()
