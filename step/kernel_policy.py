"""Persistent kernel selection, artifact retention, and boot entry management."""

from __future__ import annotations

import hashlib
import logging
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from util.misc import get_partition
from util.shell import BUILD_ROOT, HostName, build_path, chroot, run_cmd, write_file

logger = logging.getLogger(__name__)

KernelMode = Literal["normal", "latest", "usb"]

PREVIOUS_ROOT = Path("/mnt/previous")
POLICY_ROOT = build_path("/var/lib/arch-setup/kernel-policy")
ARTIFACT_ROOT = POLICY_ROOT / "artifacts"
STATE_PATH = POLICY_ROOT / "state"
STAGING_ROOT = POLICY_ROOT / "staging"
ESP_KERNEL_ROOT = build_path("/boot/arch-setup/kernels")

_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]+$")


@dataclass
class PolicyState:
    """The durable kernel policy shared by the builder and the installed OS."""

    policy: str = "latest"
    hostname: str = ""
    active_id: str = ""
    active_version: str = ""
    pinned_id: str = ""
    pinned_version: str = ""
    retained_id: str = ""
    retained_version: str = ""
    pending_id: str = ""
    pending_version: str = ""
    pending_policy: str = ""
    fallback_id: str = ""
    fallback_version: str = ""
    fallback_policy: str = ""
    last_failed_id: str = ""
    last_result: str = ""

    @classmethod
    def from_file(cls, path: Path | None = None) -> "PolicyState":
        if path is None:
            path = STATE_PATH
        if not path.is_file():
            return cls()

        values: dict[str, str] = {}
        for line in path.read_text().splitlines():
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()

        state = cls(
            policy=values.get("POLICY", "latest"),
            hostname=values.get("HOSTNAME", ""),
            active_id=values.get("ACTIVE_ID", ""),
            active_version=values.get("ACTIVE_VERSION", ""),
            pinned_id=values.get("PINNED_ID", ""),
            pinned_version=values.get("PINNED_VERSION", ""),
            retained_id=values.get("RETAINED_ID", ""),
            retained_version=values.get("RETAINED_VERSION", ""),
            pending_id=values.get("PENDING_ID", ""),
            pending_version=values.get("PENDING_VERSION", ""),
            pending_policy=values.get("PENDING_POLICY", ""),
            fallback_id=values.get("FALLBACK_ID", ""),
            fallback_version=values.get("FALLBACK_VERSION", ""),
            fallback_policy=values.get("FALLBACK_POLICY", ""),
            last_failed_id=values.get("LAST_FAILED_ID", ""),
            last_result=values.get("LAST_RESULT", ""),
        )
        state.validate()
        return state

    def validate(self) -> None:
        if self.policy not in {"latest", "pinned"}:
            raise RuntimeError(f"Unsupported kernel policy {self.policy!r}")
        for value_name in (
            "active_id",
            "pinned_id",
            "retained_id",
            "pending_id",
            "fallback_id",
            "last_failed_id",
        ):
            value = getattr(self, value_name)
            if value and not _SAFE_ID.fullmatch(value):
                raise RuntimeError(f"Unsafe kernel artifact ID in state: {value!r}")
        for value_name in ("pending_policy", "fallback_policy"):
            value = getattr(self, value_name)
            if value and value not in {"latest", "pinned"}:
                raise RuntimeError(f"Unsupported transition policy {value!r}")
        if self.pending_id and not self.fallback_id:
            raise RuntimeError("Kernel policy has a pending kernel but no fallback")
        if self.pending_id and not self.pending_policy:
            raise RuntimeError("Kernel policy has a pending kernel but no target policy")
        if self.pending_id and not self.fallback_policy:
            raise RuntimeError("Kernel policy has a pending kernel but no fallback policy")

    def as_text(self) -> str:
        values = (
            ("POLICY", self.policy),
            ("HOSTNAME", self.hostname),
            ("ACTIVE_ID", self.active_id),
            ("ACTIVE_VERSION", self.active_version),
            ("PINNED_ID", self.pinned_id),
            ("PINNED_VERSION", self.pinned_version),
            ("RETAINED_ID", self.retained_id),
            ("RETAINED_VERSION", self.retained_version),
            ("PENDING_ID", self.pending_id),
            ("PENDING_VERSION", self.pending_version),
            ("PENDING_POLICY", self.pending_policy),
            ("FALLBACK_ID", self.fallback_id),
            ("FALLBACK_VERSION", self.fallback_version),
            ("FALLBACK_POLICY", self.fallback_policy),
            ("LAST_FAILED_ID", self.last_failed_id),
            ("LAST_RESULT", self.last_result),
        )
        return "".join(f"{key}={value}\n" for key, value in values)


@dataclass(frozen=True)
class KernelArtifact:
    artifact_id: str
    version: str
    path: Path


def load_policy_state() -> PolicyState:
    """Load the policy from the persistent build mount."""
    return PolicyState.from_file()


def prepare_for_build(kernel: str, mode: KernelMode, install: bool = False) -> PolicyState:
    """Validate durable state before pacstrap changes the build tree.

    A pending trial is intentionally a hard stop. The installed health service
    must either bless it or boot the retained fallback before another update
    is allowed to replace the evidence.
    """
    state = load_policy_state()
    if state.pending_id:
        raise RuntimeError(
            "A kernel trial is still pending. Reboot once so the health check "
            "can bless the candidate or restore the fallback, then retry the build."
        )

    if state.active_id:
        _require_artifact(state.active_id)
    if state.retained_id:
        _require_artifact(state.retained_id)

    if not install and mode == "normal" and state.policy == "pinned":
        if not state.pinned_id:
            raise RuntimeError("Kernel policy is pinned but no pinned artifact is recorded")
        _require_artifact(state.pinned_id)

    logger.info(
        "Kernel policy before build: policy=%s active=%s pinned=%s mode=%s",
        state.policy,
        state.active_id or "none",
        state.pinned_id or "none",
        mode,
    )
    return state


def capture_previous_active(kernel: str, main_disk: str | None = None) -> None:
    """Capture the pre-build kernel when upgrading an older installation.

    Builds created before kernel policy support have no persistent artifact.
    The previous @clean snapshot and the current ESP files are still mounted,
    so preserve them before pacstrap overwrites the package-owned filenames.
    """
    state = load_policy_state()
    if state.active_id:
        if main_disk is not None:
            active = _require_artifact(state.active_id)
            entries = [(active, "current", False)]
            retained = _artifact_or_none(state.retained_id)
            if retained is not None and retained.artifact_id != active.artifact_id:
                entries.append((retained, "retained fallback", False))
            for artifact, _label, _counted in entries:
                _copy_artifact_to_esp(artifact)
            _write_boot_entries(main_disk, kernel, entries)
        return
    if not PREVIOUS_ROOT.is_dir():
        raise RuntimeError("Previous @clean mount is unavailable; no legacy fallback can be captured")

    staging = STAGING_ROOT / "previous"
    _remove_path(staging)
    try:
        artifact = _capture_artifact(
            source_root=PREVIOUS_ROOT,
            boot_root=BUILD_ROOT / "boot",
            kernel=kernel,
            destination=staging,
        )
    except FileNotFoundError as error:
        raise RuntimeError(
            f"Could not capture the pre-build kernel as a fallback: {error}"
        ) from error

    logger.info(
        "Captured legacy active kernel %s as staged fallback artifact %s",
        artifact.version,
        artifact.artifact_id,
    )
    if main_disk is not None:
        # The package-owned root filenames must be removed before pacstrap.
        # Install this managed rescue entry first so a failed build still has
        # a bootable kernel and an old @clean root.
        _copy_artifact_to_esp(artifact)
        _write_boot_entries(
            main_disk,
            kernel,
            [(artifact, "legacy fallback", False)],
        )


def restore_pinned_kernel(kernel: str, artifact_id: str) -> KernelArtifact:
    """Restore a retained kernel image and module tree into the new root."""
    artifact = _require_artifact(artifact_id)
    _install_artifact_modules(artifact, kernel, replace=True)
    _copy_artifact_boot_files(artifact, kernel)
    chroot(f"depmod -a {artifact.version}")
    logger.info("Restored pinned kernel artifact %s (%s)", artifact.artifact_id, artifact.version)
    return artifact


def finalize_kernel_policy(
    main_disk: str,
    kernel: str,
    hostname: HostName,
    mode: KernelMode,
    install: bool = False,
) -> None:
    """Persist the new kernel artifacts and write boot-counted entries."""
    state = load_policy_state()

    if mode == "normal" and state.policy == "pinned" and not install:
        if not state.pinned_id:
            raise RuntimeError("Pinned kernel policy has no artifact to restore")
        candidate = restore_pinned_kernel(kernel, state.pinned_id)
        target_policy = "pinned"
    else:
        candidate = _capture_artifact(
            source_root=BUILD_ROOT,
            boot_root=BUILD_ROOT / "boot",
            kernel=kernel,
            destination=None,
        )
        target_policy = "pinned" if mode == "usb" else "latest"

    previous = _materialize_staged_previous()
    baseline_id = state.active_id
    baseline_version = state.active_version
    if not baseline_id and previous is not None:
        baseline_id = previous.artifact_id
        baseline_version = previous.version
        state = PolicyState(
            policy="latest",
            hostname=str(hostname),
            active_id=baseline_id,
            active_version=baseline_version,
        )
    if not install and not baseline_id:
        raise RuntimeError(
            "Cannot update without a retained fallback kernel; the previous kernel "
            "could not be captured"
        )

    if baseline_id:
        fallback = _require_artifact(baseline_id)
        if not baseline_version:
            baseline_version = fallback.version
    else:
        fallback = None

    if fallback is not None:
        # A package rebuild can reuse the same kernel release while shipping a
        # different kernel ABI (for example, an older repository build with
        # the same 6.18.42-1-cachyos-lts version).  There can only be one
        # /usr/lib/modules/<release> tree in the root filesystem, so retaining
        # the candidate tree makes the fallback kernel load the wrong modules.
        # Keep the known-good fallback for non-pinned same-release updates.
        if (
            mode != "usb"
            and candidate.artifact_id != fallback.artifact_id
            and candidate.version == fallback.version
        ):
            logger.warning(
                "Candidate %s has the same release as fallback %s; "
                "retaining the fallback instead of trialing an ambiguous ABI",
                candidate.artifact_id,
                fallback.artifact_id,
            )
            _install_artifact_modules(fallback, kernel, replace=True)
            _copy_artifact_boot_files(fallback, kernel)
            chroot(f"depmod -a {fallback.version}")
            candidate = fallback
        else:
            _install_artifact_modules(fallback, kernel, replace=False)

    retained = _artifact_or_none(state.retained_id)
    if retained is not None:
        _install_artifact_modules(retained, kernel, replace=False)

    candidate_is_current = (
        baseline_id == candidate.artifact_id and state.policy == target_policy
    )
    policy_changed_without_kernel_change = (
        baseline_id == candidate.artifact_id and state.policy != target_policy
    )

    if fallback is None:
        new_state = PolicyState(
            policy=target_policy,
            hostname=str(hostname),
            active_id=candidate.artifact_id,
            active_version=candidate.version,
            pinned_id=candidate.artifact_id if target_policy == "pinned" else "",
            pinned_version=candidate.version if target_policy == "pinned" else "",
            last_result="initial",
        )
        entries = [(candidate, "current", False)]
    elif candidate_is_current or policy_changed_without_kernel_change:
        new_state = state
        new_state.hostname = str(hostname)
        new_state.policy = target_policy
        new_state.pinned_id = candidate.artifact_id if target_policy == "pinned" else ""
        new_state.pinned_version = candidate.version if target_policy == "pinned" else ""
        new_state.last_result = (
            "policy-updated" if policy_changed_without_kernel_change else "unchanged"
        )
        entries = [(candidate, "current", False)]
        if retained is not None and retained.artifact_id != candidate.artifact_id:
            entries.append((retained, "retained fallback", False))
    else:
        new_state = state
        new_state.hostname = str(hostname)
        new_state.pending_id = candidate.artifact_id
        new_state.pending_version = candidate.version
        new_state.pending_policy = target_policy
        new_state.fallback_id = fallback.artifact_id
        new_state.fallback_version = fallback.version
        new_state.fallback_policy = state.policy
        new_state.last_result = "trial-pending"
        entries = [
            (candidate, "candidate", True),
            (fallback, "fallback", False),
        ]
        if retained is not None and retained.artifact_id not in {
            candidate.artifact_id,
            fallback.artifact_id,
        }:
            entries.append((retained, "retained fallback", False))

    new_state.validate()
    _write_policy_state(new_state)

    for artifact, _label, _counted in entries:
        _copy_artifact_to_esp(artifact)
    _write_boot_entries(main_disk, kernel, entries)
    _remove_stale_boot_entries({artifact.artifact_id for artifact, _, _ in entries})
    _prune_artifacts(
        {
            artifact.artifact_id
            for artifact, _, _ in entries
        }
        | {new_state.active_id, new_state.retained_id, new_state.pending_id},
    )

    logger.info(
        "Kernel policy staged: policy=%s active=%s candidate=%s fallback=%s",
        new_state.policy,
        new_state.active_id,
        new_state.pending_id or "none",
        new_state.fallback_id or "none",
    )


def install_kernel_health_service() -> None:
    """Install the boot-assessment service and user-facing helper commands."""
    health_script = _health_script()
    commit_script = _commit_script()
    status_script = _status_script()
    bad_script = _bad_script()

    write_file(build_path("/usr/local/bin/arch-setup-kernel-health"), health_script, mode=0o755)
    write_file(build_path("/usr/local/bin/arch-setup-kernel-commit"), commit_script, mode=0o755)
    write_file(build_path("/usr/local/bin/arch-setup-kernel-status"), status_script, mode=0o755)
    write_file(build_path("/usr/local/bin/arch-setup-kernel-bad"), bad_script, mode=0o755)

    service = """[Unit]
Description=Assess the newly booted Arch kernel
After=mount-persisting-dirs.service sddm.service NetworkManager.service
Before=boot-complete.target systemd-boot-check-no-failures.service
Requires=mount-persisting-dirs.service

[Service]
Type=oneshot
ExecStart=/usr/local/bin/arch-setup-kernel-health
TimeoutStartSec=150

[Install]
WantedBy=graphical.target
RequiredBy=boot-complete.target
"""
    write_file(
        build_path("/etc/systemd/system/arch-setup-kernel-health.service"),
        service,
    )
    chroot("systemctl enable arch-setup-kernel-health.service")
    chroot("systemctl enable systemd-boot-check-no-failures.service")

    dropin = """[Service]
ExecStartPost=/usr/local/bin/arch-setup-kernel-commit
"""
    write_file(
        build_path(
            "/etc/systemd/system/systemd-bless-boot.service.d/arch-setup-kernel-policy.conf"
        ),
        dropin,
    )


def _capture_artifact(
    source_root: Path,
    boot_root: Path,
    kernel: str,
    destination: Path | None,
) -> KernelArtifact:
    module_root = source_root / "usr/lib/modules"
    module_name = _module_name(kernel)
    package_name = _package_name(kernel)
    module_dirs = sorted(path for path in module_root.glob(f"*-{module_name}") if path.is_dir())
    runtime_dirs = [path for path in module_dirs if (path / "vmlinuz").is_file()]
    if len(runtime_dirs) == 1:
        module_dirs = runtime_dirs
    if len(module_dirs) != 1:
        raise RuntimeError(
            f"Expected exactly one {kernel} module tree in {module_root}, found {module_dirs}"
        )
    module_dir = module_dirs[0]
    version = module_dir.name
    kernel_image = boot_root / f"vmlinuz-{package_name}"
    initramfs = boot_root / f"initramfs-{package_name}.img"
    if not kernel_image.is_file():
        raise FileNotFoundError(kernel_image)
    if not initramfs.is_file():
        raise FileNotFoundError(initramfs)

    artifact_id = _artifact_id(version, kernel_image, initramfs, module_dir)
    artifact_path = destination or ARTIFACT_ROOT / artifact_id
    _remove_path(artifact_path)
    artifact_path.mkdir(parents=True, exist_ok=True)
    shutil.copy2(kernel_image, artifact_path / "vmlinuz")
    shutil.copy2(initramfs, artifact_path / "initramfs.img")

    fallback_initramfs = boot_root / f"initramfs-{package_name}-fallback.img"
    if fallback_initramfs.is_file():
        shutil.copy2(fallback_initramfs, artifact_path / "initramfs-fallback.img")

    _copy_module_tree(module_dir, artifact_path / "modules" / version)
    ucode_dir = artifact_path / "ucode"
    ucode_dir.mkdir()
    for image in sorted(boot_root.glob("*-ucode.img")):
        shutil.copy2(image, ucode_dir / image.name)

    write_file(
        artifact_path / "metadata",
        f"ARTIFACT_ID={artifact_id}\nKERNEL={kernel}\nVERSION={version}\n",
    )
    return KernelArtifact(artifact_id, version, artifact_path)


def _artifact_id(
    version: str,
    kernel_image: Path,
    initramfs: Path,
    module_dir: Path,
) -> str:
    digest = hashlib.sha256()
    digest.update(version.encode())
    for path in (kernel_image, initramfs, module_dir / "modules.dep"):
        if not path.is_file():
            continue
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    safe_version = re.sub(r"[^A-Za-z0-9._-]", "_", version)
    return f"{safe_version}-{digest.hexdigest()[:12]}"


def _copy_module_tree(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for child in source.iterdir():
        if child.name in {"build", "source"}:
            continue
        target = destination / child.name
        if child.is_dir() and not child.is_symlink():
            shutil.copytree(child, target, symlinks=True)
        else:
            shutil.copy2(child, target, follow_symlinks=False)


def _install_artifact_modules(
    artifact: KernelArtifact,
    kernel: str,
    replace: bool,
) -> None:
    source = artifact.path / "modules" / artifact.version
    if not source.is_dir():
        raise RuntimeError(f"Kernel artifact has no module tree: {source}")
    module_root = BUILD_ROOT / "usr/lib/modules"
    module_root.mkdir(parents=True, exist_ok=True)

    preserved_links: dict[str, Path] = {}
    preserved_paths: dict[str, Path] = {}
    preserve_root = module_root.parent / f".arch-setup-preserved-{artifact.version}"
    destination = module_root / artifact.version
    if replace and destination.is_dir():
        if preserve_root.exists():
            _remove_path(preserve_root)
        preserve_root.mkdir(parents=True)
        for link_name in ("build", "source"):
            link = destination / link_name
            if link.is_symlink():
                preserved_links[link_name] = link.readlink()
            elif link.exists():
                preserved_path = preserve_root / link_name
                shutil.move(str(link), str(preserved_path))
                preserved_paths[link_name] = preserved_path

    if replace:
        for current in module_root.glob(f"*-{_module_name(kernel)}"):
            _remove_path(current)

    if destination.exists():
        if replace:
            _remove_path(destination)
        else:
            logger.warning(
                "Keeping existing module tree %s; retained artifact %s has the same version",
                destination,
                artifact.artifact_id,
            )
            return
    _copy_module_tree(source, destination)
    for link_name, target in preserved_links.items():
        (destination / link_name).symlink_to(target)
    for link_name, preserved_path in preserved_paths.items():
        shutil.move(str(preserved_path), str(destination / link_name))
    if preserve_root.exists():
        _remove_path(preserve_root)


def _copy_artifact_boot_files(artifact: KernelArtifact, kernel: str) -> None:
    package_name = _package_name(kernel)
    shutil.copy2(artifact.path / "vmlinuz", BUILD_ROOT / "boot" / f"vmlinuz-{package_name}")
    shutil.copy2(artifact.path / "initramfs.img", BUILD_ROOT / "boot" / f"initramfs-{package_name}.img")
    fallback = artifact.path / "initramfs-fallback.img"
    if fallback.is_file():
        shutil.copy2(
            fallback,
            BUILD_ROOT / "boot" / f"initramfs-{package_name}-fallback.img",
        )
    for image in (artifact.path / "ucode").glob("*.img"):
        shutil.copy2(image, BUILD_ROOT / "boot" / image.name)


def _copy_artifact_to_esp(artifact: KernelArtifact) -> None:
    destination = ESP_KERNEL_ROOT / artifact.artifact_id
    _remove_path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy2(artifact.path / "vmlinuz", destination / "vmlinuz")
    shutil.copy2(artifact.path / "initramfs.img", destination / "initramfs.img")
    fallback = artifact.path / "initramfs-fallback.img"
    if fallback.is_file():
        shutil.copy2(fallback, destination / "initramfs-fallback.img")
    ucode_destination = destination / "ucode"
    ucode_destination.mkdir()
    for image in (artifact.path / "ucode").glob("*.img"):
        shutil.copy2(image, ucode_destination / image.name)


def _write_boot_entries(
    main_disk: str,
    kernel: str,
    entries: list[tuple[KernelArtifact, str, bool]],
) -> None:
    del kernel  # The entry refers to the versioned artifact path instead.
    partition = get_partition(main_disk, 2)
    boot_partition = get_partition(main_disk, 1)
    luks_uuid = _blkid_value(partition, "luks")
    boot_uuid = _blkid_value(boot_partition, "boot")

    entries_dir = build_path("/boot/loader/entries")
    entries_dir.mkdir(parents=True, exist_ok=True)
    for artifact, label, counted in entries:
        suffix = "+3" if counted else ""
        entry_name = f"arch-setup-{artifact.artifact_id}{suffix}.conf"
        ucode_images = sorted((artifact.path / "ucode").glob("*.img"))
        initrd_lines = "".join(
            f"initrd  /arch-setup/kernels/{artifact.artifact_id}/ucode/{image.name}\n"
            for image in ucode_images
        )
        options = (
            f"arch_setup_kernel={artifact.artifact_id} "
            f"bootlog=UUID={boot_uuid} rd.log=all rd.debug "
            f"cryptdevice=UUID={luks_uuid}:root:allow-discards "
            "root=/dev/mapper/root rootflags=subvol=@ rw"
        )
        content = (
            f"title   Arch ({label})\n"
            f"version {artifact.version}\n"
            f"linux   /arch-setup/kernels/{artifact.artifact_id}/vmlinuz\n"
            f"{initrd_lines}"
            f"initrd  /arch-setup/kernels/{artifact.artifact_id}/initramfs.img\n"
            f"options {options}\n"
        )
        write_file(entries_dir / entry_name, content)

    loader_conf = """default arch-setup-*.conf
timeout 10
console-mode max
editor yes
"""
    write_file(build_path("/boot/loader/loader.conf"), loader_conf)


def _blkid_value(partition: str, label: str) -> str:
    temp_path = Path(f"/tmp/arch-setup-{label}-uuid")
    run_cmd(f"blkid -s UUID -o value {partition} > {temp_path}")
    value = temp_path.read_text().strip()
    run_cmd(f"rm -f {temp_path}")
    if not value:
        raise RuntimeError(f"Could not determine UUID for {partition}")
    return value


def _remove_stale_boot_entries(keep_ids: set[str]) -> None:
    entries_dir = build_path("/boot/loader/entries")
    if entries_dir.is_dir():
        for entry in entries_dir.glob("arch-setup-*.conf"):
            match = re.fullmatch(r"arch-setup-(.+?)(?:\+\d+(?:-\d+)?)?\.conf", entry.name)
            if match and match.group(1) not in keep_ids:
                _remove_path(entry)

    if ESP_KERNEL_ROOT.is_dir():
        for artifact_dir in ESP_KERNEL_ROOT.iterdir():
            if artifact_dir.is_dir() and artifact_dir.name not in keep_ids:
                _remove_path(artifact_dir)


def _prune_artifacts(keep_ids: set[str]) -> None:
    if not ARTIFACT_ROOT.is_dir():
        return
    for artifact_dir in ARTIFACT_ROOT.iterdir():
        if artifact_dir.is_dir() and artifact_dir.name not in keep_ids:
            _remove_path(artifact_dir)


def _materialize_staged_previous() -> KernelArtifact | None:
    staging = STAGING_ROOT / "previous"
    metadata = staging / "metadata"
    if not metadata.is_file():
        return None
    values = _read_metadata(metadata)
    artifact_id = values.get("ARTIFACT_ID", "")
    version = values.get("VERSION", "")
    if not artifact_id or not version:
        raise RuntimeError(f"Invalid staged kernel metadata: {metadata}")
    if not _SAFE_ID.fullmatch(artifact_id):
        raise RuntimeError(f"Invalid staged kernel artifact ID: {artifact_id}")
    destination = ARTIFACT_ROOT / artifact_id
    _remove_path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(staging, destination, symlinks=True)
    _remove_path(staging)
    return KernelArtifact(artifact_id, version, destination)


def _read_metadata(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key] = value
    return values


def _artifact_or_none(artifact_id: str) -> KernelArtifact | None:
    if not artifact_id:
        return None
    return _require_artifact(artifact_id)


def _require_artifact(artifact_id: str) -> KernelArtifact:
    if not _SAFE_ID.fullmatch(artifact_id):
        raise RuntimeError(f"Invalid kernel artifact ID: {artifact_id!r}")
    path = ARTIFACT_ROOT / artifact_id
    metadata = path / "metadata"
    if not metadata.is_file():
        raise RuntimeError(f"Kernel artifact {artifact_id} is missing metadata at {metadata}")
    values = _read_metadata(metadata)
    version = values.get("VERSION", "")
    if not version or not (path / "vmlinuz").is_file() or not (path / "initramfs.img").is_file():
        raise RuntimeError(f"Kernel artifact {artifact_id} is incomplete")
    return KernelArtifact(artifact_id, version, path)


def _write_policy_state(state: PolicyState) -> None:
    state.validate()
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = STATE_PATH.with_suffix(".new")
    temporary.write_text(state.as_text())
    temporary.chmod(0o644)
    temporary.replace(STATE_PATH)


def _remove_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def _package_name(kernel: str) -> str:
    return kernel if kernel.startswith("linux-") else f"linux-{kernel}"


def _module_name(kernel: str) -> str:
    return kernel.removeprefix("linux-")


def _health_script() -> str:
    return r'''#!/bin/bash
set -u

state_file=/var/lib/arch-setup/kernel-policy/state

state_value() {
    local key="$1"
    awk -F= -v wanted="$key" '$1 == wanted { print substr($0, index($0, "=") + 1); exit }' "$state_file"
}

write_state() {
    local policy="$1"
    local hostname="$2"
    local active_id="$3"
    local active_version="$4"
    local pinned_id="$5"
    local pinned_version="$6"
    local retained_id="$7"
    local retained_version="$8"
    local pending_id="$9"
    local pending_version="${10}"
    local pending_policy="${11}"
    local fallback_id="${12}"
    local fallback_version="${13}"
    local fallback_policy="${14}"
    local last_failed_id="${15}"
    local last_result="${16}"
    local temporary="${state_file}.new"

    mkdir -p "$(dirname "$state_file")"
    umask 077
    {
        printf 'POLICY=%s\n' "$policy"
        printf 'HOSTNAME=%s\n' "$hostname"
        printf 'ACTIVE_ID=%s\n' "$active_id"
        printf 'ACTIVE_VERSION=%s\n' "$active_version"
        printf 'PINNED_ID=%s\n' "$pinned_id"
        printf 'PINNED_VERSION=%s\n' "$pinned_version"
        printf 'RETAINED_ID=%s\n' "$retained_id"
        printf 'RETAINED_VERSION=%s\n' "$retained_version"
        printf 'PENDING_ID=%s\n' "$pending_id"
        printf 'PENDING_VERSION=%s\n' "$pending_version"
        printf 'PENDING_POLICY=%s\n' "$pending_policy"
        printf 'FALLBACK_ID=%s\n' "$fallback_id"
        printf 'FALLBACK_VERSION=%s\n' "$fallback_version"
        printf 'FALLBACK_POLICY=%s\n' "$fallback_policy"
        printf 'LAST_FAILED_ID=%s\n' "$last_failed_id"
        printf 'LAST_RESULT=%s\n' "$last_result"
    } > "$temporary"
    mv -f "$temporary" "$state_file"
    chmod 0644 "$state_file"
}

if [ ! -r "$state_file" ]; then
    exit 0
fi

pending_id="$(state_value PENDING_ID)"
[ -n "$pending_id" ] || exit 0

pending_version="$(state_value PENDING_VERSION)"
pending_policy="$(state_value PENDING_POLICY)"
fallback_id="$(state_value FALLBACK_ID)"
fallback_version="$(state_value FALLBACK_VERSION)"
fallback_policy="$(state_value FALLBACK_POLICY)"
hostname_value="$(state_value HOSTNAME)"
active_id="$(state_value ACTIVE_ID)"
active_version="$(state_value ACTIVE_VERSION)"
pinned_id="$(state_value PINNED_ID)"
pinned_version="$(state_value PINNED_VERSION)"
retained_id="$(state_value RETAINED_ID)"
retained_version="$(state_value RETAINED_VERSION)"
booted_id="$(sed -n 's/.*arch_setup_kernel=\([^ ]*\).*/\1/p' /proc/cmdline)"

if [ "$booted_id" = "$fallback_id" ]; then
    printf 'arch-setup-kernel-health: candidate %s failed; retaining fallback %s\n' "$pending_id" "$fallback_id"
    if [ "$fallback_policy" = pinned ]; then
        pinned_id="$fallback_id"
        pinned_version="$fallback_version"
    else
        pinned_id=""
        pinned_version=""
    fi
    write_state "$fallback_policy" "$hostname_value" "$fallback_id" "$fallback_version" \
        "$pinned_id" "$pinned_version" "$retained_id" "$retained_version" \
        "" "" "" "" "" "" "$pending_id" "fallback"
    exit 0
fi

if [ "$booted_id" != "$pending_id" ]; then
    printf 'arch-setup-kernel-health: refusing to assess unknown boot artifact %s\n' "$booted_id" >&2
    exit 1
fi

check_ready() {
    systemctl is-active --quiet sddm || return 1
    systemctl is-active --quiet NetworkManager || return 1
    if [ "$hostname_value" = macbook ]; then
        [ -e /sys/module/applesmc ] || return 1
        [ -e /sys/module/sbs ] || return 1
        if [ ! -e /sys/class/power_supply/BAT0 ] \
            && [ ! -e /sys/class/power_supply/macsmc-battery ]; then
            return 1
        fi
    fi
    return 0
}

attempt=0
while [ "$attempt" -lt 120 ]; do
    if check_ready; then
        printf 'arch-setup-kernel-health: candidate %s passed kernel and desktop checks\n' "$pending_id"
        exit 0
    fi
    attempt=$((attempt + 1))
    sleep 1
done

printf 'arch-setup-kernel-health: candidate %s did not pass health checks\n' "$pending_id" >&2
exit 1
'''


def _commit_script() -> str:
    return r'''#!/bin/bash
set -u

state_file=/var/lib/arch-setup/kernel-policy/state

state_value() {
    local key="$1"
    awk -F= -v wanted="$key" '$1 == wanted { print substr($0, index($0, "=") + 1); exit }' "$state_file"
}

[ -r "$state_file" ] || exit 0
pending_id="$(state_value PENDING_ID)"
[ -n "$pending_id" ] || exit 0
booted_id="$(sed -n 's/.*arch_setup_kernel=\([^ ]*\).*/\1/p' /proc/cmdline)"
[ "$booted_id" = "$pending_id" ] || exit 0

policy="$(state_value PENDING_POLICY)"
hostname_value="$(state_value HOSTNAME)"
pending_version="$(state_value PENDING_VERSION)"
fallback_id="$(state_value FALLBACK_ID)"
fallback_version="$(state_value FALLBACK_VERSION)"
retained_id="$fallback_id"
retained_version="$fallback_version"
pinned_id=""
pinned_version=""
if [ "$policy" = pinned ]; then
    pinned_id="$pending_id"
    pinned_version="$pending_version"
fi

temporary="${state_file}.new"
umask 077
{
    printf 'POLICY=%s\n' "$policy"
    printf 'HOSTNAME=%s\n' "$hostname_value"
    printf 'ACTIVE_ID=%s\n' "$pending_id"
    printf 'ACTIVE_VERSION=%s\n' "$pending_version"
    printf 'PINNED_ID=%s\n' "$pinned_id"
    printf 'PINNED_VERSION=%s\n' "$pinned_version"
    printf 'RETAINED_ID=%s\n' "$retained_id"
    printf 'RETAINED_VERSION=%s\n' "$retained_version"
    printf 'PENDING_ID=\nPENDING_VERSION=\nPENDING_POLICY=\n'
    printf 'FALLBACK_ID=\nFALLBACK_VERSION=\nFALLBACK_POLICY=\n'
    printf 'LAST_FAILED_ID=\nLAST_RESULT=healthy\n'
} > "$temporary"
mv -f "$temporary" "$state_file"
chmod 0644 "$state_file"
printf 'arch-setup-kernel-commit: candidate %s is now the active %s kernel policy\n' "$pending_id" "$policy"
'''


def _status_script() -> str:
    return r'''#!/bin/bash
set -u

state_file=/var/lib/arch-setup/kernel-policy/state
printf 'Running kernel: %s\n' "$(uname -r)"
printf 'Boot artifact: %s\n' "$(sed -n 's/.*arch_setup_kernel=\([^ ]*\).*/\1/p' /proc/cmdline)"
if [ -r "$state_file" ]; then
    awk -F= '/^(POLICY|ACTIVE_ID|ACTIVE_VERSION|PINNED_ID|PINNED_VERSION|RETAINED_ID|RETAINED_VERSION|PENDING_ID|PENDING_VERSION|PENDING_POLICY|FALLBACK_ID|FALLBACK_VERSION|FALLBACK_POLICY|LAST_FAILED_ID|LAST_RESULT)=/ { print }' "$state_file"
else
    printf 'Kernel policy state: not initialized\n'
fi
'''


def _bad_script() -> str:
    return r'''#!/bin/bash
set -u
if [ ! -x /usr/lib/systemd/systemd-bless-boot ]; then
    echo "systemd-bless-boot is unavailable" >&2
    exit 1
fi
echo "Marking the current boot artifact bad; reboot to use the retained fallback."
exec /usr/lib/systemd/systemd-bless-boot bad
'''
