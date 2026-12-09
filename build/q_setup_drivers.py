from util.shell import HostName


def q_setup_drivers(hostname: HostName) -> None:
    """Out-of-tree drivers. Currently installs nothing on any host.

    The MacBook's CS8409 audio driver (github.com/davidjo/snd_hda_macbookpro)
    was built here against ``linux-cachyos-lts-headers``. It is disabled until
    the CachyOS LTS kernel's i915 regression is fixed: the MacBook runs an
    older kernel than the headers package in the repositories, so the module
    cannot be built. The removed implementation is in the git history of this
    file (commit bd91a9b and earlier).
    """
