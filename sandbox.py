import logging
import argparse
from config.loader import load_config
from config.utils import detect_hostname
from utils.e_configure_system import install_packages_paru, setup_sandbox_dir, wrap_dot_desktop_files

# Configure root logger to show all log levels (DEBUG and above)
logging.basicConfig(level=logging.DEBUG, format='%(levelname)s - %(name)s - %(message)s')


def install_sandboxed(package_name: str, username: str):
    """Install a package sandboxed on the live system."""
    # Install the package
    install_packages_paru([package_name], username, root="", needed=True)
    # Create sandbox directory (using package name as sandbox key)
    setup_sandbox_dir(username, package_name, root="")
    # Wrap .desktop files with bwrap
    wrap_dot_desktop_files(package_name, sandbox_key=package_name, username=username, root="")


def main():
    parser = argparse.ArgumentParser(description="Install a sandboxed AUR package on live system")
    parser.add_argument("package", help="AUR package name to install")
    args = parser.parse_args()

    hostname = detect_hostname()
    config = load_config(hostname)

    install_sandboxed(args.package, config.username)


if __name__ == "__main__":
    main()
