import logging
import subprocess
from utils.shell import run_cmd

logger = logging.getLogger(__name__)


# Check if CachyOS repos are already in pacman.conf (e.g., running from CachyOS live ISO)
def cachyos_repos_already_configured():
    result = subprocess.run(["grep", "-q", r"\[cachyos", "/etc/pacman.conf"])
    return result.returncode == 0


def detect_cpu_architecture():
    """Detect the best CachyOS repo variant for this CPU.

    Returns the mirrorlist suffix: 'znver4', 'v4', 'v3', or '' (generic).
    Priority: znver4 > v4 > v3 > generic
    """
    # Check /proc/cpuinfo for AMD Zen 4/5 CPU support
    try:
        with open("/proc/cpuinfo", "r") as f:
            cpuinfo = f.read()

        # Parse vendor, family, and model
        vendor = None
        family = None
        model = None
        for line in cpuinfo.splitlines():
            if "vendor_id" in line and not vendor:
                vendor = line.split(":")[1].strip()
            elif line.startswith("cpu family"):
                family = int(line.split(":")[1].strip())
            elif line.startswith("model") and ":" in line:
                model = int(line.split(":")[1].strip())

            if vendor and family and model:
                break

        # AMD Zen 4/5 detection
        if vendor == "AuthenticAMD" and family == 25:
            # Zen 4: models 0x60-0x6F (Raphael), 0x70-0x7F (Phoenix)
            # Zen 5: models 0xA0-0xAF (Granite Ridge)
            if (0x60 <= model <= 0x7F) or (0xA0 <= model <= 0xAF):
                logger.info(f"Detected AMD Zen 4/5 CPU (family={family}, model={model}) - using znver4 repos")
                return "znver4"
    except Exception as e:
        logger.debug(f"Failed to detect Zen4/5 from /proc/cpuinfo: {e}")

    # Check for x86-64-v4 ISA level support
    result = subprocess.run(
        ["/lib/ld-linux-x86-64.so.2", "--help"],
        capture_output=True,
        text=True
    )
    # Look for "x86-64-v4 (supported, searched)" in the output
    if "x86-64-v4 (supported, searched)" in result.stdout:
        logger.info("Detected x86-64-v4 support - using v4 repos")
        return "v4"

    # Check for x86-64-v3 ISA level support
    if "x86-64-v3 (supported, searched)" in result.stdout:
        logger.info("Detected x86-64-v3 support - using v3 repos")
        return "v3"

    # Fallback to generic repos for older CPUs
    logger.info("Using generic repos (no v3/v4 support detected)")
    return ""


def enable_zram_swap():
    """Add extra zram swap for low-RAM systems running from live ISO."""
    # zramctl --find creates a new device, sets size, and outputs the path
    # We pipe it to mkswap and swapon in one command
    run_cmd("modprobe zram")
    run_cmd("device=$(zramctl --find --size 8G) && mkswap $device && swapon $device")


def d_setup_os_core(packages: list[str], hostname: str = "", mode: str = "install"):
    if mode == "install":
        if hostname == "laptop":
            enable_zram_swap()
        run_cmd("pacman -Syy")
        configure_cachyos_package_repos()

    copy_package_configs()
    # Clear boot partition to avoid file conflicts from previous installs
    run_cmd("rm -rf /mnt/build/boot/*")
    # Use yes to automatically accept default choices (1) for provider selection prompts
    run_cmd(f"yes 1 | pacstrap -C /mnt/build/etc/pacman.conf /mnt/build {' '.join(packages)}")
    run_cmd("genfstab -U /mnt/build | grep -v 'bind' >> /mnt/build/etc/fstab")
    # Fix subvolume reference: fstab generated with @build, but root should use @ after snapshot
    run_cmd("sed -i 's/subvol=@build/subvol=@/g' /mnt/build/etc/fstab")


def configure_cachyos_package_repos():
    """Download and install CachyOS repos (only needed on vanilla Arch live ISO)."""
    # Skip if already on CachyOS - repos are already configured
    if cachyos_repos_already_configured():
        logger.info("CachyOS repos already configured, skipping setup")
        return
    run_cmd("curl https://mirror.cachyos.org/cachyos-repo.tar.xz -o /tmp/cachyos-repo.tar.xz")
    run_cmd("tar xvf /tmp/cachyos-repo.tar.xz -C /tmp")
    run_cmd("yes | (cd /tmp/cachyos-repo && ./cachyos-repo.sh --install)")
    run_cmd("rm -rf /tmp/cachyos-repo /tmp/cachyos-repo.tar.xz")


def copy_package_configs():
    run_cmd("mkdir -p /mnt/build/etc/pacman.d")
    run_cmd("mkdir -p /mnt/build/usr/share/pacman/keyrings")
    # Without: pacstrap can't find CachyOS mirrors
    run_cmd("cp /etc/pacman.d/cachyos* /mnt/build/etc/pacman.d/")
    # Without: can't verify CachyOS package signatures
    run_cmd("cp /usr/share/pacman/keyrings/cachyos* /mnt/build/usr/share/pacman/keyrings/")
    # Without: installs vanilla Arch packages not CachyOS
    run_cmd("cp /etc/pacman.conf /mnt/build/etc/pacman.conf")
    # Without: can't verify any packages, pacstrap fails
    run_cmd("cp -a /etc/pacman.d/gnupg /mnt/build/etc/pacman.d/")
    # Without: can't resolve mirror URLs
    run_cmd("cp /etc/resolv.conf /mnt/build/etc/resolv.conf")

    # Configure the optimal CachyOS mirrorlist based on CPU capabilities
    configure_optimal_mirrorlist("/mnt/build/etc/pacman.conf")


def configure_optimal_mirrorlist(pacman_conf_path: str):
    """Update pacman.conf to use the optimal CachyOS mirrorlist for this CPU."""
    import os

    # Detect the best repo variant for this CPU
    arch_suffix = detect_cpu_architecture()

    # Build the mirrorlist filename based on detected architecture
    if arch_suffix:
        mirrorlist = f"cachyos-{arch_suffix}-mirrorlist"
    else:
        mirrorlist = "cachyos-mirrorlist"

    # Extract the base directory from pacman_conf_path to check for mirrorlist files
    pacman_d_dir = os.path.join(os.path.dirname(pacman_conf_path), "pacman.d")
    mirrorlist_path = os.path.join(pacman_d_dir, mirrorlist)

    # Verify the mirrorlist file exists, fallback to generic if not
    if not os.path.exists(mirrorlist_path):
        logger.warning(f"{mirrorlist} not found, falling back to generic cachyos-mirrorlist")
        mirrorlist = "cachyos-mirrorlist"
        arch_suffix = ""

    logger.info(f"Configuring pacman.conf to use {mirrorlist}")

    # The v3/v4 mirrorlist files use $arch_v3/$arch_v4 variables which pacman doesn't understand
    # We need to replace them with hardcoded arch strings (x86_64_v3, x86_64_v4, x86_64_znver4)
    if arch_suffix:
        arch_string = f"x86_64_{arch_suffix}" if arch_suffix != "znver4" else "x86_64_znver4"
        # Replace $arch_v3, $arch_v4, etc. with the actual architecture string
        run_cmd(
            f"sed -i 's|\\$arch_{arch_suffix}|{arch_string}|g' {mirrorlist_path}"
        )
        logger.info(f"Replaced $arch_{arch_suffix} with {arch_string} in {mirrorlist}")

    # For v3/v4 systems, add architecture-specific repos BEFORE the generic cachyos repo
    # Pacman tries repos from top to bottom, so this gives priority to optimized packages
    # while keeping generic [cachyos] as fallback for packages without v3/v4 variants (e.g., paru)
    if arch_suffix:
        repo_name = f"cachyos-{arch_suffix}"
        # Check if the repo already exists to avoid duplicates
        import subprocess
        result = subprocess.run(
            ["grep", "-q", f"^\\[{repo_name}\\]", pacman_conf_path],
            capture_output=True
        )
        if result.returncode != 0:
            # Insert the v3/v4 repo section before the existing [cachyos] section
            # The [cachyos] section keeps its existing Include line pointing to cachyos-mirrorlist
            run_cmd(
                f"sed -i '/^\\[cachyos\\]/i [{repo_name}]\\nInclude = /etc/pacman.d/{mirrorlist}\\n' {pacman_conf_path}"
            )
            logger.info(f"Added [{repo_name}] repo before [cachyos] for optimized packages")
        else:
            logger.info(f"[{repo_name}] repo already exists in pacman.conf, skipping")