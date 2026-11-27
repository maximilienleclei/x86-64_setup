#!/usr/bin/python
"""Publish Headscale's node names for Clip Send's hub (desktop only).

The hub accepts a device's client certificate only while a Headscale node
of the same name exists, so deleting a lost device's node
(`sudo headscale nodes delete -i <id>`) revokes its Clip Send access too,
over the tailnet or the internet. Listing nodes needs root and the hub runs
as the user: this writes the names, one per line, to NODES, every minute
(x86-64-setup-clipsend-nodes.timer). Names aren't secret.
"""

import json
import os
import subprocess
import sys
import tempfile

NODES = "/run/x86-64-setup-clipsend/nodes"


def node_names(listing: str) -> list[str]:
    return sorted({node["given_name"] for node in json.loads(listing) or []})


def main() -> int:
    listing = subprocess.run(
        ["headscale", "nodes", "list", "-o", "json"],
        check=True, capture_output=True, text=True, timeout=60,
    ).stdout
    names = node_names(listing)
    directory = os.path.dirname(NODES)
    os.makedirs(directory, mode=0o755, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=directory, delete=False) as file:
        file.write("".join(f"{name}\n" for name in names))
    os.chmod(file.name, 0o644)
    os.replace(file.name, NODES)
    return 0


if __name__ == "__main__":
    sys.exit(main())
