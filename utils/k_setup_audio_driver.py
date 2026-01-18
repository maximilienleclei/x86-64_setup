from utils.shell import run_cmd


def k_setup_audio_driver(hostname: str):
    """Build and install CS8409 audio driver for MacBook laptops."""
    if hostname != "laptop":
        # Only needed for MacBook laptops
        return

    # Install kernel headers matching the installed kernel
    run_cmd("arch-chroot /mnt/build pacman -S --noconfirm --needed linux-cachyos-lts-headers wget")

    # Detect the installed kernel version inside the chroot
    # We need to pass this to the install script because uname -r returns the host kernel version
    kernel_version_cmd = "arch-chroot /mnt/build bash -c 'ls /usr/lib/modules/ | grep cachyos-lts | head -n1'"
    kernel_version_result = run_cmd(kernel_version_cmd, exit_on_non_zero_returncode=True)

    # The kernel version is output to stdout, but run_cmd returns CommandInfo
    # We need to capture it differently - run with subprocess directly
    import subprocess
    kernel_version = subprocess.run(
        kernel_version_cmd,
        shell=True,
        capture_output=True,
        text=True
    ).stdout.strip()

    if not kernel_version:
        raise RuntimeError("Could not detect installed kernel version in /usr/lib/modules/")

    # Clone the CS8409 driver repository and run install script with explicit kernel version
    build_dir = "/tmp/snd_hda_macbookpro_build"
    # The install script's Makefile runs 'depmod -a' which uses uname -r (host kernel)
    # We need to patch the Makefile to use the correct kernel version
    run_cmd(f"""arch-chroot /mnt/build bash -c '
        rm -rf {build_dir} &&
        git clone https://github.com/davidjo/snd_hda_macbookpro.git {build_dir} &&
        cd {build_dir} &&
        sed -i "s/depmod -a/depmod -a {kernel_version}/" Makefile &&
        ./install.cirrus.driver.sh {kernel_version}
    '""")

    # Clean up
    run_cmd(f"arch-chroot /mnt/build rm -rf {build_dir}")
