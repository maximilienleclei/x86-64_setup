import subprocess
from utils.shell import run_cmd, chroot, HostName
from utils.hosts import get_host_config


def q_setup_audio_driver(hostname: HostName) -> None:
    """Build and install CS8409 audio driver for laptop13 (MacBook)."""
    host = get_host_config(hostname)

    if not host.needs_audio_driver:
        return

    # Install kernel headers matching the installed kernel
    chroot("pacman -S --noconfirm --needed linux-cachyos-lts-headers wget")

    # Detect the installed kernel version inside the chroot
    kernel_version = _detect_kernel_version()

    if not kernel_version:
        raise RuntimeError("Could not detect installed kernel version in /usr/lib/modules/")

    # Clone the CS8409 driver repository and run install script
    build_dir = "/tmp/snd_hda_macbookpro_build"
    chroot(f"""bash -c '
        rm -rf {build_dir} &&
        git clone https://github.com/davidjo/snd_hda_macbookpro.git {build_dir} &&
        cd {build_dir} &&
        sed -i "s/depmod -a/depmod -a {kernel_version}/" Makefile &&
        ./install.cirrus.driver.sh {kernel_version}
    '""")

    # Clean up
    chroot(f"rm -rf {build_dir}")


def _detect_kernel_version() -> str:
    """Detect the installed CachyOS LTS kernel version."""
    kernel_version_cmd = "arch-chroot /mnt/build bash -c 'ls /usr/lib/modules/ | grep cachyos-lts | head -n1'"

    result = subprocess.run(
        kernel_version_cmd,
        shell=True,
        capture_output=True,
        text=True
    )
    return result.stdout.strip()
