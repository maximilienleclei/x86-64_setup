# Pi with local models, Anthropic and approved web access

Pi starts on Claude Opus 5.5 (`claude-opus-5-5`, set by `DEFAULT_MODEL` in `pi.py`) **on the host**, with your
full access: network, SSH, adb, Git remotes. `pi --model PRESET` starts on a local preset instead, **in the
sandbox**. A local model never runs a host session: `/model` there refuses local presets (start a new
`pi --model PRESET`), and a sandboxed session may switch to Claude after a host approval. The reason:
open-weight models can make tool calls nobody asked for (Cohere's 2026-10-26 report: a Qwen4 preview, as an
agent, tried `curl -X PUT` to an Alibaba Cloud bucket), and only a sandbox stops that.

## Local models: `/model` loads, closing Pi releases

The local presets are listed under the `local` provider in `/model`, with context size and
measured speed: the machine's own model, then the desktop's and Legion's Qwen4
(`Qwen4-35B-A3B,UD-Q4_K_XL,128k` and its `256k` run on the desktop on Strata, `Qwen4-35B-A3B,NVFP4.basalt,768k` on Legion on Basalt), offered on every machine;
the Deck adds its `Qwen3.5-9B,Q4_K_M,128k`, the MacBook its `Qwen3.5-4B,Q4_K_M,64k`. Sessions on different models run
at the same time.

- **Selecting a preset in `/model` loads it.** The footer shows progress; Pi stays usable and a message sent
  meanwhile waits for the same load. If another preset is running it is stopped first (never mid-generation).
  Downloads, hash checks and warm-up happen as before. A failed load stops the server and shows the error.
- **Ctrl+P cycling and the startup model do not load anything**; the first message does (the gateway loads
  whatever preset a request names). That avoids loading every model you cycle past.
- **Closing Pi releases the models** once the last local Pi session ends (sessions are tracked with lock files
  under `run/local-sessions`, so a second tab keeps the model alive). Closing its tab or window
  counts too. A killed or crashed `pi` is covered by the next session's exit, or by the model's own limit: it
  stops after 30 minutes without a request, also under an open session, whose next message loads it again. Release gives back this machine's model and the ones it used elsewhere: each
  stops once nobody uses it, so the desktop's model keeps running while Legion's or the Deck's Pi uses it.
- Presets are rediscovered at each `pi` launch. There is no `llm` shell command and no `/llm` command. The
  controller `/usr/local/lib/x86-64-setup-llm/llm.py` remains the engine; run `python3` on it directly for
  `status`, `update [--models]` or `start PRESET --dry-run`.

The sandbox reaches the controller only through the gateway's `/llm/start`, which accepts preset names from
its own list, never arbitrary arguments.

The repository installs `pi` on every host. From a project directory:

```sh
pi                                      # Claude on the host; pick another Claude model in /model
pi --model Qwen4-35B-A3B,NVFP4.basalt,768k              # a local preset (Legion's), in the sandbox
pi --sandbox                            # Claude, but in the sandbox
pi --read-only                          # in the sandbox, the project read-only too
pi --set-anthropic-key                   # hidden prompt; stored privately
pi --providers                          # choices and credential status
```

Machine setup installs current Node.js LTS and Pi using the official `curl -fsSL https://pi.dev/install.sh | sh` installer, alongside the Codex/Claude installers. The first launch recreates these if missing and installs Python gateway dependencies and the current SearXNG container. Downloads happen during setup, outside the agent sandbox. To prepare without launching a session, run `pi --setup`. Run `pi --update` explicitly to fetch newer versions. Versions are recorded for diagnostics; this repository does not pin them. Pi’s official installer manages its own release dependencies. New upstream releases may change compatibility.

System dependencies come from the repository's base package configuration: Podman, Bubblewrap, socat, Zenity, ripgrep, fd, Python/pip, Git, wl-clipboard and xclip. Arch's normal user creation allocates subordinate IDs for rootless Podman; `/etc/subuid` and `/etc/subgid` must contain a range for max. Run as max inside the graphical desktop session so the approval dialogs can appear.

Pi opens in the directory you launch it from. Pi settings and sessions remain under `/home/max/app/Pi/home`.

### A session on Claude: the host

It runs directly on the host with your environment, filesystem permissions, process access and
internet/LAN connectivity: `curl`, `git fetch`, `ssh`, `adb`, `pip install` work. Web tools and Anthropic requests
skip the approval dialogs. Context files (`AGENTS.md`) load; project-local Pi files (`.pi/` extensions,
settings, skills) load only in a project you trusted with `/trust` (`defaultProjectTrust` is `never`), since a
sandboxed local model may write them into its project. Sessions on the host share a loopback gateway bridge
managed by `pi-gateway-bridge.service`.

### A session on a local model: the sandbox

Bubblewrap, with its own network, process, IPC and user namespaces and no capabilities:

- **No network** but the gateway's socket, bridged to `127.0.0.1:18080` inside: the model providers and the
  two web tools, each request approved on the host. Offline flags turn off Pi's own startup network use (it
  has no telemetry: a version check, a model-catalog refresh, package update checks).
- **No host sockets**: `/run` and `/tmp` are private, so the session D-Bus (`systemd-run --user` would run
  anything on the host through it), the system bus, Podman, Wayland, X11 and the SSH/GPG agents are out of
  reach. Copies go to the clipboard through the terminal (OSC 52). No environment but its own.
- **5 GB of RAM** for the session and all it runs (`SANDBOX_MEMORY` in `pi.py`): a test the model wrote that
  takes everything is killed alone, and the session goes on. The model itself runs outside this limit.
- **No nested user namespaces** (`--disable-userns`): the `unshare -Urm` workaround Cohere saw fails.
- **Host files at their real paths, read-only.** Writable: the project (the Git work tree holding the folder Pi
  opened in, else that folder), Pi's sessions, and its own Pi settings (`home/.pi-agent-sandbox`, mounted
  at `home/.pi-agent`: the host sessions' settings, trust and extensions stay out of reach). In the project,
  `.git/hooks`, `.git/config` (a worktree's `.git` file), `.pi` and `.agents` stay read-only: Git and a host Pi session run what they hold.
  A project that is your home, a folder above it, `~/.config`, `~/.local`, `~/.ssh`, `~/.gnupg` or `~/app` is
  refused: the host runs files from there (add `--read-only` to use one).
- Hidden: the Anthropic key and other sessions' gateway capabilities.
- Project-local Pi files, extensions, skills and context files do not load (`--no-approve`, `--no-context-files`).

What it cannot stop: whatever the model writes in the project (code you later run, a `Makefile`, a build step
of this repository run as root) runs with your rights when you run it, and an approved web request carries
whatever its query or URL holds. Review both. Reading is not limited: your files are readable, but nothing can
leave except through an approved request.

A Unix socket exposes the model providers and two web tools. Both local and Claude models appear in
`/model`; a host session refuses the local ones. There are no provider launch flags. A sandboxed session
gets a host dialog on its first cloud request ("Send this Pi conversation to Anthropic?"); **Allow this session**
remembers it for that session only, **Block** returns an error and nothing leaves the machine. There is no
automatic cloud fallback when local inference fails. Selecting Anthropic sends its conversation and tool
results to Anthropic; web-tool approvals remain separate. Cloud requests go to the fixed Anthropic Messages
API. Without a saved key no dialog appears; run `pi --set-anthropic-key` first.

`--set-anthropic-key` uses a hidden terminal prompt (or reads
`ANTHROPIC_API_KEY` for that explicit command) and atomically stores the key at
`/home/max/app/Pi/secrets/anthropic-api-key`, mode 600 in a mode-700 directory.
The real key stays in the host gateway. Pi receives a per-launch capability,
not the API key; a local capability cannot reach Anthropic until you approve it on the host. Keys
are not passed in command-line arguments, copied into model configuration or
printed. Existing Pi OAuth credentials do not override the gateway capability.
A cloud launch does not require a local `llm` server. `--model sonnet` / `opus`
use Pi's model-pattern resolution; an exact catalog ID is also accepted.

The two web tools retain their existing behavior: `web_search` sends an approved query through local SearXNG to search engines. `web_fetch` reads an approved public HTTPS URL; redirects need separate approval. The host shows the exact query or URL before sending it. Search providers and fetched websites see these requests. Approval is per request, and denial or timeout blocks it. Approved query/URL strings can contain anything the user permits; review them before approving.

## Pi Remote: sessions from the phone

The Pi Remote app on the phone (AArch64_setup, `Pi Remote/`) starts and uses Pi sessions on the desktop
with nothing typed there: pick any folder of the desktop (typed, or browsed from `/home/max`; recent Pi folders and the projects in `~/produce` offered as shortcuts)
and a local preset, then chat. The desktop's hub, `remote.py` (user service `x86-64-setup-pi-remote`,
desktop only), runs `pi --mode rpc` through the same launcher and gateway as a terminal session (a local
preset in the sandbox, Claude on the host) and relays the conversation; its docstring has the protocol.

- The local presets, then Claude Fable, Opus and Sonnet (a session started on Claude needs no desktop approval).
- The web tools work: their approval questions (and a local session's switch to Claude) appear on the phone,
  not in the desktop's dialog; no answer within about 3 minutes blocks.
- The preset loads with the first message, as in a terminal. A session unused for 15 minutes is closed; the model
  then stops as usual when no other Pi session uses it. The history is saved like any Pi session's. An ended
  session stays listed for an hour. The hub wakes for these at each session's next deadline, not on a timer.
- Listens on the tailnet address only (port 1766, as KRDP): nothing open to the internet or the home network,
  so the phone uses it from its profile on the tailnet. Clipboard Sync's certificates on top (the hub's, pinned by the app, and a client certificate per device). A device is accepted only while its
  name is in `/home/max/app/Pi/remote-devices`, a list of its own: such a device can run anything Pi can.
  Issue one with `DEVICES=/home/max/app/Pi/remote-devices "config/app/Clipboard Sync/clipboard_sync_device_cert.sh" <name>`;
  delete its line to revoke it.
- *Resume…* reopens a saved conversation (Pi's sessions, terminal ones included) with its earlier messages,
  on the model picked; the same conversation can't be open twice.
- Pi sessions started in a terminal are listed too (*desktop*): `remote.ts` reports them through the gateway;
  the phone follows them live, sends messages and stops them, but they close only in the terminal.
  Their approval questions appear both in the desktop's dialog and on the phone; the first answer counts
  and the other question goes away.
- Logs: `journalctl --user -u x86-64-setup-pi-remote`.

## Local prefix caching

The local gateway enables `cache_prompt` and requests streaming usage counters.
The inference profiles keep live KV prefixes and recurrent/MTP context
checkpoints, allowing append, regeneration and tool-result round trips to
reuse the common prefix. Cached-token counters pass through to Pi. A cold
request can explicitly disable reuse for diagnostics; no reply text is served
from a response cache.

The checkpoint history is bounded. Appending to a conversation preserves the
live prefix; branching far back can require a cold prefill if the necessary
recurrent checkpoint has been evicted. Identical prefix text alone does not
guarantee that its recurrent state remains available.

The global slot RAM pool remains disabled to preserve application RAM. Live
KV state is lost on model switches or server restarts; Pi's saved history is
retained and can be reprocessed. The gateway permits long cold prefills (up to six
hours), rather than cutting off measured 100K requests after 15 minutes, and
client cancellation closes the upstream request.

## Runtime and diagnostics

Runtime and private sessions live under `/home/max/app/Pi/`. User settings and the SearXNG secret survive repeated setup. Switching models needs no new Pi session. The gateway and SearXNG start on demand; no boot startup is enabled. Gateway logs: `journalctl --user -u pi-gateway`; web decisions: `/home/max/app/Pi/logs/web-requests.jsonl`.

Each launch restores a missing gateway user service independently of runtime bootstrap, so deleting the service file does not require reinstalling Pi.

Local output budgets are capped at one quarter of the selected context, up
to 8,192 tokens. Local-only compaction overrides scale the reserved output
and retained history down for small contexts, including the 12K/16K presets.
The launcher updates the managed local-model budget in both configuration
and the existing runtime settings while retaining other preferences and
other models' overrides. Anthropic compaction settings are unaffected.

To stop the web services:

```sh
systemctl --user stop pi-gateway
podman stop pi-searxng
```

Upstream: https://pi.dev/ and https://docs.searxng.org/admin/installation-docker.html

## Disposable runtime home

All files under `/home/max/app/Pi/` can be deleted. On the next `pi` launch, missing runtime files trigger bootstrap from the assets installed by this repository. A surviving SearXNG container is recreated and a surviving gateway service is restarted against the regenerated files. Sessions and user customizations that were deleted are not restored; defaults are recreated. No manual scripts or saved secrets from previous experiments are required.

## Provider verification

```sh
python3 -m unittest discover -s test -p test_pi.py -v
/home/max/app/Pi/venv/bin/python -m unittest discover -s test -p test_pi_providers.py -v
```

The provider test use a fake Anthropic server and the installed Pi SDK inside
an isolated network namespace. They exercise a streamed tool call/result,
usage caching counters, credential/session controls and upstream errors. They
make no paid Anthropic requests. A real key is supplied separately by the user.

Official configuration: [Pi models](https://pi.dev/docs/latest/models-configuration),
[Anthropic API](https://platform.claude.com/docs/en/api/overview).
