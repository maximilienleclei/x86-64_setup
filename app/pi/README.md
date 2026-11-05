# Pi with local inference and approved web access

The repository installs `pi` on both hosts. From a project directory:

```sh
llm start desktop                # or legion / dual
pi
```

Machine setup installs current Node.js LTS and Pi using the official `curl -fsSL https://pi.dev/install.sh | sh` installer, alongside the Codex/Claude installers. The first launch recreates these if missing and installs Python gateway dependencies and the current SearXNG container. Downloads happen during setup, outside the agent sandbox. To prepare without launching a session, run `pi --setup`. Run `pi --update` explicitly to fetch newer versions. Versions are recorded for diagnostics; this repository does not pin them. Pi’s official installer manages its own release dependencies. New upstream releases may change compatibility.

System dependencies come from the repository's base package configuration: Podman, Bubblewrap, socat, Zenity, ripgrep, fd, Python/pip and Git. Arch's normal user creation allocates subordinate IDs for rootless Podman; `/etc/subuid` and `/etc/subgid` must contain a range for max. Run as max inside the graphical desktop session so the approval dialogs can appear.

Pi opens in the directory you launch it from. The host filesystem is available at its real paths with your user permissions, including other projects, your real home and SSH files. Pi settings and sessions remain under `/home/max/app/pi/home`. `pi --read-only` makes the host filesystem read-only except Pi state and temporary files.

Bubblewrap still creates separate network and process namespaces, and offline flags disable Pi startup network operations. Direct Internet/LAN connections are blocked. Full filesystem access exposes host Unix sockets and writable host configuration, so this is no longer a strong containment boundary against bypassing the approved web gateway through host services.

A Unix socket exposes only the local model and two web tools. `web_search` sends an approved query through local SearXNG to search engines. `web_fetch` reads an approved public HTTPS URL; redirects need separate approval. The host shows the exact query or URL before sending it. Search providers and fetched websites see these requests. Approval is per request, and denial or timeout blocks it. Approved query/URL strings can contain anything the user permits; review them before approving.

Runtime and private sessions live under `/home/max/app/pi/`. User settings and the SearXNG secret survive repeated setup. `llm start` updates the model's context limit; start a new Pi session after changing LLM profiles. The gateway and SearXNG start on demand; no boot startup is enabled. Gateway logs: `journalctl --user -u pi-gateway`; web decisions: `/home/max/app/pi/logs/web-requests.jsonl`.

Each launch restores a missing gateway user service independently of runtime bootstrap, so deleting the service file does not require reinstalling Pi.

To stop the web services:

```sh
systemctl --user stop pi-gateway
podman stop pi-searxng
```

Upstream: https://pi.dev/ and https://docs.searxng.org/admin/installation-docker.html

## Disposable runtime home

All files under `/home/max/app/pi/` can be deleted. On the next `pi` launch, missing runtime files trigger bootstrap from the assets installed by this repository. A surviving SearXNG container is recreated and a surviving gateway service is restarted against the regenerated files. Sessions and user customizations that were deleted are not restored; defaults are recreated. No manual scripts or saved secrets from previous experiments are required.
