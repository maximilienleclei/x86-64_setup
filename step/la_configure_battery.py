import shutil
from pathlib import Path

import step.laa_setup_battery_limits as battery_limits
import step.lab_install_battery_launcher as battery_launcher
import step.lac_read_apple_metadata as apple_metadata
import step.lad_setup_apple_battery as apple_battery
import step.lae_patch_apple_btf as apple_btf
import step.laf_setup_tlp as tlp
from util.shell import HostName, build_path, chroot, run_cmd, write_file


def _setup_tlp() -> None:
    """Forward MacBook TLP setup to its child module."""
    tlp._setup_tlp(build_path_fn=build_path, write_file_fn=write_file)


def _setup_battery_charge_limit(hostname: HostName) -> None:
    """Forward host-native battery charge-limit setup."""
    battery_limits._setup_battery_charge_limit(
        hostname,
        build_path_fn=build_path,
        write_file_fn=write_file,
        chroot_fn=chroot,
    )


def _install_battery_charge_launcher() -> None:
    """Forward installation of the graphical battery charge launcher."""
    battery_launcher._install_battery_charge_launcher(
        build_path_fn=build_path,
        write_file_fn=write_file,
    )


def _read_pacman_desc(path: Path) -> dict[str, str]:
    return apple_metadata._read_pacman_desc(path)


def _installed_package_metadata(package_name: str) -> dict[str, str]:
    return apple_metadata._installed_package_metadata(
        package_name,
        build_path_fn=build_path,
        read_desc_fn=_read_pacman_desc,
    )


def _verify_kernel_package_pair(kernel: str) -> None:
    apple_metadata._verify_kernel_package_pair(
        kernel,
        installed_package_metadata_fn=_installed_package_metadata,
    )


def _installed_kernel_releases(kernel: str) -> list[str]:
    return apple_metadata._installed_kernel_releases(
        kernel,
        build_path_fn=build_path,
    )


def _setup_apple_battery(kernel: str) -> None:
    """Forward Apple battery-driver setup to its child modules."""
    apple_battery._setup_apple_battery(
        kernel,
        build_path_fn=build_path,
        write_file_fn=write_file,
        chroot_fn=chroot,
        verify_kernel_package_pair_fn=_verify_kernel_package_pair,
        strip_apple_dkms_btf_fn=_strip_apple_dkms_btf,
        installed_kernel_releases_fn=_installed_kernel_releases,
    )


def _patch_tlp_macbook_plugin() -> None:
    apple_btf._patch_tlp_macbook_plugin(build_path_fn=build_path)


def _find_apple_dkms_modules(modules_root: Path, dkms_root: Path) -> list[Path]:
    return apple_btf._find_apple_dkms_modules(modules_root, dkms_root)


def _strip_apple_dkms_btf() -> None:
    apple_btf._strip_apple_dkms_btf(
        build_path_fn=build_path,
        run_cmd_fn=run_cmd,
        find_modules_fn=_find_apple_dkms_modules,
        find_objcopy_fn=_find_objcopy,
    )


def _find_objcopy() -> str:
    return apple_btf._find_objcopy(which_fn=shutil.which)
