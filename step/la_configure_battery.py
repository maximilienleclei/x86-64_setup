import logging
import shlex
import shutil
from pathlib import Path

from util.shell import chroot, run_cmd, write_file, build_path, HostName

log = logging.getLogger(__name__)

_BATTERY_LIMIT_SERVICE = "arch-setup-battery-limit.service"


_DECK_BATTERY_LIMIT_SCRIPT = """#!/bin/sh
set -u

limit=80
attempt=0

while [ "$attempt" -lt 30 ]; do
    # The Deckify kernel exposes the Deck-specific control through hwmon.
    # hwmonN is not stable, so identify the device by its name attribute.
    for name_path in /sys/class/hwmon/hwmon*/name; do
        [ -r "$name_path" ] || continue
        [ "$(cat "$name_path" 2>/dev/null)" = "steamdeck_hwmon" ] || continue

        target="${name_path%/name}/max_battery_charge_level"
        [ -w "$target" ] || continue
        if printf '%s\\n' "$limit" > "$target" 2>/dev/null &&
            [ "$(cat "$target" 2>/dev/null)" = "$limit" ]; then
            echo "Set Steam Deck battery charge limit to ${limit}%"
            exit 0
        fi
    done

    # Keep a fallback for kernels that expose the standard power-supply ABI.
    for target in /sys/class/power_supply/BAT*/charge_control_end_threshold; do
        [ -w "$target" ] || continue
        if printf '%s\\n' "$limit" > "$target" 2>/dev/null &&
            [ "$(cat "$target" 2>/dev/null)" = "$limit" ]; then
            echo "Set battery charge limit to ${limit}% via $target"
            exit 0
        fi
    done

    attempt=$((attempt + 1))
    /usr/bin/sleep 1
done

echo "Steam Deck battery charge-limit control is unavailable" >&2
exit 1
"""


_LEGION_BATTERY_LIMIT_SCRIPT = """#!/bin/sh
set -u

limit=80
attempt=0

while [ "$attempt" -lt 30 ]; do
    # Prefer the standard ABI when this firmware exposes an arbitrary limit.
    for target in /sys/class/power_supply/BAT*/charge_control_end_threshold; do
        [ -w "$target" ] || continue
        if printf '%s\\n' "$limit" > "$target" 2>/dev/null &&
            [ "$(cat "$target" 2>/dev/null)" = "$limit" ]; then
            echo "Set Lenovo battery charge limit to ${limit}% via $target"
            exit 0
        fi
    done

    # Newer ideapad_laptop versions expose Lenovo's fixed Long Life mode as
    # charge_types (and, on some kernels, its singular compatibility alias).
    # The EC, rather than Linux, determines whether that mode stops at 60% or
    # 80% on a particular Legion firmware.
    for target in \
        /sys/class/power_supply/BAT*/charge_types \
        /sys/class/power_supply/BAT*/charge_type; do
        [ -w "$target" ] || continue
        if printf '%s\\n' "Long_Life" > "$target" 2>/dev/null; then
            current="$(cat "$target" 2>/dev/null)"
            case "$current" in
                Long_Life|"Long Life"|*"[Long_Life]"*|*"[Long Life]"*)
                    echo "Enabled Lenovo Long Life battery mode; the firmware controls its fixed cap"
                    exit 0
                    ;;
            esac
        fi
    done

    # Compatibility path for ideapad_laptop versions before charge_type.
    for target in /sys/bus/platform/drivers/ideapad_acpi/VPC2004:*/conservation_mode; do
        [ -w "$target" ] || continue
        if printf '%s\\n' 1 > "$target" 2>/dev/null &&
            [ "$(cat "$target" 2>/dev/null)" = 1 ]; then
            echo "Enabled Lenovo conservation mode; the firmware controls its fixed cap"
            exit 0
        fi
    done

    attempt=$((attempt + 1))
    /usr/bin/sleep 1
done

echo "Lenovo battery charge-limit control is unavailable" >&2
exit 1
"""

def _setup_tlp() -> None:
    """Configure TLP power management for the MacBook."""
    tlp_path = build_path("/etc/tlp.d/01-battery-sag-prevention.conf")
    write_file(tlp_path, """# TLP Battery Sag Prevention Configuration
# Prevents high power draw that causes voltage sag on aging batteries

# CPU Settings - Aggressive power limiting on battery
# ===================================================

# CPU frequency scaling governor
CPU_SCALING_GOVERNOR_ON_AC=schedutil
CPU_SCALING_GOVERNOR_ON_BAT=powersave

# CPU energy/performance policy (HWP.EPP)
CPU_ENERGY_PERF_POLICY_ON_AC=balance_performance
CPU_ENERGY_PERF_POLICY_ON_BAT=power

# Allow turbo boost on AC, but keep battery operation at the base-clock ceiling
CPU_BOOST_ON_AC=1
CPU_BOOST_ON_BAT=0

# Limit maximum CPU frequency on battery to the i5-7360U's 2.3 GHz base clock
CPU_SCALING_MAX_FREQ_ON_AC=0
CPU_SCALING_MAX_FREQ_ON_BAT=2300000

# Battery charge threshold (applesmc-next)
# The driver does not implement a configurable restart threshold; TLP requires
# the start value to be present, so leave it at the driver's default of 0%.
# Temporarily charge to 100% (with AC connected): sudo tlp fullcharge
# Restore the configured 80% limit: sudo tlp setcharge
START_CHARGE_THRESH_BAT0=0
STOP_CHARGE_THRESH_BAT0=80

# Minimum CPU frequency - allow CPU to go to lowest state on battery
CPU_SCALING_MIN_FREQ_ON_AC=0
CPU_SCALING_MIN_FREQ_ON_BAT=0

# Platform Profile (modern Intel/AMD systems)
PLATFORM_PROFILE_ON_AC=balanced
PLATFORM_PROFILE_ON_BAT=low-power

# Runtime Power Management
# ========================

# Enable aggressive runtime PM for all PCI(e) devices on battery
RUNTIME_PM_ON_AC=on
RUNTIME_PM_ON_BAT=auto

# PCI Express Active State Power Management (ASPM)
PCIE_ASPM_ON_AC=default
PCIE_ASPM_ON_BAT=powersupersave

# Disk Settings
# =============

# Enable MacBook mode (reduces disk writes/flushes)
DISK_IDLE_SECS_ON_AC=0
DISK_IDLE_SECS_ON_BAT=2

# NVMe power saving
AHCI_RUNTIME_PM_ON_AC=on
AHCI_RUNTIME_PM_ON_BAT=auto

# Radio Devices (WiFi, Bluetooth)
# ================================

# WiFi power saving mode
WIFI_PWR_ON_AC=off
WIFI_PWR_ON_BAT=on

# Disable Wake-on-LAN to save power
WOL_DISABLE=Y

# USB Settings
# ============

# USB autosuspend - 1 second timeout on battery for aggressive power saving
USB_AUTOSUSPEND=1
USB_AUTOSUSPEND_DISABLE_ON_SHUTDOWN=0

# Sound Settings
# ==============

# Audio power saving
SOUND_POWER_SAVE_ON_AC=0
SOUND_POWER_SAVE_ON_BAT=1
SOUND_POWER_SAVE_CONTROLLER=Y
""")


def _setup_battery_charge_limit(hostname: HostName) -> None:
    """Install a boot-time charge limit using each host's native interface.

    Steam Deck uses the ``steamdeck_hwmon`` control provided by the Deckify
    kernel. The Legion uses the standard power-supply threshold when its
    firmware exposes one, otherwise it enables ideapad_laptop's Long Life /
    conservation mode. Lenovo's latter mode has a firmware-defined cap.
    """
    if hostname == "deck":
        script = _DECK_BATTERY_LIMIT_SCRIPT
    elif hostname == "legion":
        script = _LEGION_BATTERY_LIMIT_SCRIPT
    else:
        return

    helper_path = build_path("/usr/local/libexec/arch-setup-battery-limit")
    write_file(helper_path, script, mode=0o755)

    service_path = build_path(f"/etc/systemd/system/{_BATTERY_LIMIT_SERVICE}")
    write_file(
        service_path,
        f"""[Unit]
Description=Apply the host-native 80% battery charge limit
After=systemd-udev-settle.service
Wants=systemd-udev-settle.service

[Service]
Type=oneshot
ExecStart=/usr/local/libexec/arch-setup-battery-limit
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
""",
    )
    chroot(f"systemctl enable {_BATTERY_LIMIT_SERVICE}")


def _install_battery_charge_launcher() -> None:
    """Install the graphical 80%/100% battery charge switch."""
    source_path = Path(__file__).resolve().parents[1] / "app/BatteryCharge.sh"
    launcher_path = build_path("/usr/local/bin/arch-setup-battery-charge")
    write_file(launcher_path, source_path.read_text(), mode=0o755)


def _read_pacman_desc(path: Path) -> dict[str, str]:
    """Read the scalar fields from a pacman local-database desc file."""
    values: dict[str, str] = {}
    field = ""
    for line in path.read_text().splitlines():
        if line.startswith("%") and line.endswith("%"):
            field = line.strip("%")
        elif line and field:
            values[field] = line
            field = ""
    return values


def _installed_package_metadata(package_name: str) -> dict[str, str]:
    """Return the unique installed pacman record for a package."""
    local_db = build_path("/var/lib/pacman/local")
    matches = []
    for desc in local_db.glob(f"{package_name}-*/desc"):
        metadata = _read_pacman_desc(desc)
        if metadata.get("NAME") == package_name:
            matches.append(metadata)
    if len(matches) != 1:
        raise RuntimeError(
            f"Expected one installed pacman record for {package_name}, found {len(matches)}"
        )
    return matches[0]


def _verify_kernel_package_pair(kernel: str) -> None:
    """Reject kernel/header rebuilds that only share a version string."""
    kernel_metadata = _installed_package_metadata(kernel)
    headers_metadata = _installed_package_metadata(f"{kernel}-headers")
    for field in ("VERSION", "BUILDDATE"):
        if kernel_metadata.get(field) != headers_metadata.get(field):
            raise RuntimeError(
                f"Kernel {kernel} and its headers are not the same package build: "
                f"{field}={kernel_metadata.get(field)!r} versus "
                f"{headers_metadata.get(field)!r}"
            )
    log.info(
        "Kernel and headers match: %s %s (build %s)",
        kernel,
        kernel_metadata["VERSION"],
        kernel_metadata["BUILDDATE"],
    )


def _installed_kernel_releases(kernel: str) -> list[str]:
    """Return module releases for the configured target kernel package."""
    modules_root = build_path("/usr/lib/modules")
    kernel_suffix = kernel.removeprefix("linux")
    releases = sorted(
        path.name
        for path in modules_root.iterdir()
        if path.is_dir() and path.name.endswith(kernel_suffix)
    )
    if not releases:
        raise RuntimeError(
            f"Could not find installed module release for {kernel} in {modules_root}"
        )
    return releases


def _setup_apple_battery(kernel: str) -> None:
    """Make the patched Apple battery driver load in the installed system.

    CachyOS can publish kernel and header packages with the same version but
    different build metadata. DKMS consequently builds valid-looking modules
    that the running kernel rejects with a failed BTF validation.

    The kernel and header package build identities are checked before the
    modules are finalized. BTF is debug metadata and is not needed by
    applesmc-next, so remove it from the two DKMS modules after they are built.
    Apply that transformation to both the installed modules and DKMS's own
    copies so ``dkms status`` continues to describe the installed files
    accurately. Also load the modules explicitly: applesmc is selected by a
    DMI alias rather than a hardware uevent, so relying on udev alone is not
    sufficient on a fresh image.
    """
    _verify_kernel_package_pair(kernel)
    modules_load_path = build_path("/etc/modules-load.d/apple-battery.conf")
    write_file(modules_load_path, "sbs\napplesmc\n")

    _strip_apple_dkms_btf()
    # arch-chroot does not change uname(2), so bare depmod would inspect the
    # live USB's kernel rather than the kernel installed in the target.
    for kernel_release in _installed_kernel_releases(kernel):
        chroot(f"depmod -a {shlex.quote(kernel_release)}")
    # The DKMS package hook ran before the BTF sections were removed.  Rebuild
    # the image so its module metadata is consistent with the final files.
    chroot("mkinitcpio -P")


def _patch_tlp_macbook_plugin() -> None:
    """Avoid a duplicate readonly declaration in TLP's MacBook plugin."""
    plugin_path = build_path("/usr/share/tlp/bat.d/60-macbook")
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


def _strip_apple_dkms_btf() -> None:
    """Remove incompatible BTF sections from applesmc-next DKMS modules."""
    dkms_modules = _find_apple_dkms_modules(
        build_path("/usr/lib/modules"),
        build_path("/var/lib/dkms"),
    )

    if not dkms_modules:
        raise RuntimeError("MacBook battery DKMS modules were not found")

    objcopy = _find_objcopy()
    for module_path in dkms_modules:
        quoted_module = shlex.quote(str(module_path))
        if module_path.suffix == ".zst":
            # Keep the compressed module format used by Arch.  The temporary
            # uncompressed file is placed beside the module and removed by
            # zstd only after the replacement succeeds.
            temp_path = module_path.parent / f".{module_path.stem}.btf-strip.ko"
            quoted_temp = shlex.quote(str(temp_path))
            run_cmd(f"zstd --quiet --decompress --stdout {quoted_module} > {quoted_temp}")
            run_cmd(
                f"{objcopy} --remove-section=.BTF "
                "--remove-section=.BTF.base "
                f"--remove-section=.BTF.ext {quoted_temp}"
            )
            run_cmd(
                f"zstd --quiet --force --rm {quoted_temp} -o {quoted_module}"
            )
        else:
            run_cmd(
                f"{objcopy} --remove-section=.BTF "
                "--remove-section=.BTF.base "
                f"--remove-section=.BTF.ext {quoted_module}"
            )

        log.info("Removed incompatible BTF metadata from %s", module_path)


def _find_objcopy() -> str:
    """Return an available ELF section-editing tool for the build host."""
    for executable in ("llvm-objcopy", "objcopy"):
        path = shutil.which(executable)
        if path:
            return shlex.quote(path)
    raise RuntimeError("Neither llvm-objcopy nor objcopy is available on the build host")
