import logging

from build.db_detect_cachyos import (
    CachyosRepoTier,
    _detect_cachyos_repo_tier,
)
from util.shell import HostName

logger = logging.getLogger(__name__)

# CachyOS names the Zen 4/5 repository ``znver4``, but its packages use the
# x86_64_v4 package architecture. Keep the generic x86_64 architecture first
# so Arch packages remain valid in the same transaction.
_REPO_TIER_ARCHITECTURE: dict[CachyosRepoTier, str | None] = {
    "znver4": "x86_64_v4",
    "v4": "x86_64_v4",
    "v3": "x86_64_v3",
    "generic": None,
}

# A selected optimized tier takes precedence over the less specialized tiers;
# the generic CachyOS and Arch repositories are appended below as fallbacks.
_REPO_TIER_PREFERENCE: dict[CachyosRepoTier, tuple[CachyosRepoTier, ...]] = {
    "znver4": ("znver4", "v4", "v3"),
    "v4": ("v4", "v3"),
    "v3": ("v3",),
    "generic": (),
}

_REPO_TIER_MIRRORLIST = {
    "znver4": "cachyos-v4-mirrorlist",
    "v4": "cachyos-v4-mirrorlist",
    "v3": "cachyos-v3-mirrorlist",
}

# Files pacman leaves out on one host, in the package and at every upgrade.
# The Deck: System Settings' Game Controller module. SDL opens the built-in
# controller as soon as System Settings starts, on any page, and keeps turning
# its trackpad mouse off while the firmware turns it back on: the trackpad
# freezes every few seconds while System Settings is open.
_NO_EXTRACT: dict[HostName, tuple[str, ...]] = {
    "deck": (
        "usr/lib/qt6/plugins/plasma/kcms/systemsettings/kcm_gamecontroller.so",
        "usr/share/applications/kcm_gamecontroller.desktop",
    ),
}

_REPO_TIER_LABEL = {
    "znver4": "CachyOS Zen 4/5 optimized repos",
    "v4": "CachyOS x86-64-v4 fallback repos",
    "v3": "CachyOS x86-64-v3 fallback repos",
}


def _optimized_repo_blocks(repo_tier: CachyosRepoTier) -> str:
    """Render optimized repositories in descending preference order."""
    blocks = []
    for tier in _REPO_TIER_PREFERENCE[repo_tier]:
        mirrorlist = _REPO_TIER_MIRRORLIST[tier]
        arch_variable = "$arch_v4" if tier in ("znver4", "v4") else "$arch_v3"
        blocks.append(
            f"""# {_REPO_TIER_LABEL[tier]}
[cachyos-{tier}]
Server = https://mirror.cachyos.org/repo/{arch_variable}/$repo
Include = /etc/pacman.d/{mirrorlist}

[cachyos-core-{tier}]
Server = https://mirror.cachyos.org/repo/{arch_variable}/$repo
Include = /etc/pacman.d/{mirrorlist}

[cachyos-extra-{tier}]
Server = https://mirror.cachyos.org/repo/{arch_variable}/$repo
Include = /etc/pacman.d/{mirrorlist}
"""
        )
    return "\n".join(blocks)


def generate_pacman_conf(
    hostname: HostName,
    repo_tier: CachyosRepoTier | None = None,
) -> str:
    """Generate pacman.conf with host- and CPU-appropriate repo ordering."""
    # The MacBook has a known black-screen issue with x86-64-v3 kernels.
    # Keep its package architecture and CachyOS repository generic even when
    # the CPU advertises v3 support.
    if hostname == "macbook":
        selected_tier: CachyosRepoTier = "generic"
    else:
        selected_tier = repo_tier or _detect_cachyos_repo_tier()
    preferred_tiers = _REPO_TIER_PREFERENCE[selected_tier]
    architectures = ["x86_64"]
    for tier in preferred_tiers:
        architecture = _REPO_TIER_ARCHITECTURE[tier]
        if architecture and architecture not in architectures:
            architectures.append(architecture)

    logger.info(
        f"Using CachyOS {selected_tier} preference for {hostname}: "
        f"{' > '.join((*preferred_tiers, 'generic', 'Arch'))}"
    )
    optimized_repos = _optimized_repo_blocks(selected_tier)
    no_extract = "".join(
        f"NoExtract = {path}\n" for path in _NO_EXTRACT.get(hostname, ())
    )

    return f"""#
# /etc/pacman.conf
#

[options]
HoldPkg     = pacman glibc
Architecture = {' '.join(architectures)}
Color
ILoveCandy
VerbosePkgLists
DisableDownloadTimeout
ParallelDownloads = 10
DownloadUser = alpm
SigLevel    = Required DatabaseOptional
LocalFileSigLevel = Optional
{no_extract}{optimized_repos}

# CachyOS generic fallback
[cachyos]
Server = https://mirror.cachyos.org/repo/$arch/$repo
Include = /etc/pacman.d/cachyos-mirrorlist

# Arch repos
[core]
Include = /etc/pacman.d/mirrorlist

[extra]
Include = /etc/pacman.d/mirrorlist

[multilib]
Include = /etc/pacman.d/mirrorlist
"""
