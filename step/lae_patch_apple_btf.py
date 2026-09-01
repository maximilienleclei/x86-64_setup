import logging
import shlex
import shutil
from collections.abc import Callable
from pathlib import Path

from util.shell import build_path, run_cmd

log = logging.getLogger(__name__)


def _patch_tlp_macbook_plugin(*, build_path_fn=build_path) -> None:
    """Avoid a duplicate readonly declaration in TLP's MacBook plugin."""
    plugin_path = build_path_fn("/usr/share/tlp/bat.d/60-macbook")
    if not plugin_path.is_file():
        log.warning("TLP MacBook battery plugin is missing: %s", plugin_path)
        return

    content = plugin_path.read_text()
    patched = content.replace(
        "readonly BATDRV_APPLESMC_MD=",
        "BATDRV_APPLESMC_MD=",
        1,
    )
    if patched != content:
        plugin_path.write_text(patched)
        log.info("Patched TLP MacBook plugin readonly declaration")


def _find_apple_dkms_modules(modules_root: Path, dkms_root: Path) -> list[Path]:
    """Find installed and DKMS-built copies of the Apple battery modules."""
    module_paths = set()

    if modules_root.is_dir():
        for kernel_dir in modules_root.iterdir():
            dkms_dir = kernel_dir / "updates/dkms"
            for module_name in ("sbs", "applesmc"):
                for suffix in (".ko.zst", ".ko"):
                    module_path = dkms_dir / f"{module_name}{suffix}"
                    if module_path.is_file():
                        module_paths.add(module_path)

    if dkms_root.is_dir():
        for module_dir in dkms_root.rglob("module"):
            if not module_dir.is_dir():
                continue
            for module_name in ("sbs", "applesmc"):
                for suffix in (".ko.zst", ".ko"):
                    module_path = module_dir / f"{module_name}{suffix}"
                    if module_path.is_file():
                        module_paths.add(module_path)

    return sorted(module_paths)


def _strip_apple_dkms_btf(
    *,
    build_path_fn=build_path,
    run_cmd_fn=run_cmd,
    find_modules_fn=_find_apple_dkms_modules,
    find_objcopy_fn: Callable[[], str] | None = None,
) -> None:
    """Remove incompatible BTF sections from applesmc-next DKMS modules."""
    dkms_modules = find_modules_fn(
        build_path_fn("/usr/lib/modules"),
        build_path_fn("/var/lib/dkms"),
    )

    if not dkms_modules:
        raise RuntimeError("MacBook battery DKMS modules were not found")

    # The facade injects the resolver so tests and the build-host lookup use
    # the same path. Resolve it before interpolating the command; passing the
    # callable itself would produce a shell command containing its repr.
    objcopy = find_objcopy_fn() if find_objcopy_fn else _find_objcopy()
    for module_path in dkms_modules:
        quoted_module = shlex.quote(str(module_path))
        if module_path.suffix == ".zst":
            # Keep the compressed module format used by Arch.  The temporary
            # uncompressed file is placed beside the module and removed by
            # zstd only after the replacement succeeds.
            temp_path = module_path.parent / f".{module_path.stem}.btf-strip.ko"
            quoted_temp = shlex.quote(str(temp_path))
            run_cmd_fn(f"zstd --quiet --decompress --stdout {quoted_module} > {quoted_temp}")
            run_cmd_fn(
                f"{objcopy} --remove-section=.BTF "
                "--remove-section=.BTF.base "
                f"--remove-section=.BTF.ext {quoted_temp}"
            )
            run_cmd_fn(
                f"zstd --quiet --force --rm {quoted_temp} -o {quoted_module}"
            )
        else:
            run_cmd_fn(
                f"{objcopy} --remove-section=.BTF "
                "--remove-section=.BTF.base "
                f"--remove-section=.BTF.ext {quoted_module}"
            )

        log.info("Removed incompatible BTF metadata from %s", module_path)


def _find_objcopy(*, which_fn=shutil.which) -> str:
    """Return an available ELF section-editing tool for the build host."""
    for executable in ("llvm-objcopy", "objcopy"):
        path = which_fn(executable)
        if path:
            return shlex.quote(path)
    raise RuntimeError("Neither llvm-objcopy nor objcopy is available on the build host")
