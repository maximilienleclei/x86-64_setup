def get_partition(disk: str, num: int) -> str:
    # Returns partition path (e.g., disk="/dev/nvme0n1", num=2 -> "/dev/nvme0n1p2")
    # /dev/disk/by-id/nvme-XXX -> /dev/disk/by-id/nvme-XXX-part2
    if "/disk/by-id/" in disk:
        return f"{disk}-part{num}"
    # /dev/nvme0n1 -> /dev/nvme0n1p2
    if "nvme" in disk:
        return f"{disk}p{num}"
    # /dev/sda -> /dev/sda2
    return f"{disk}{num}"