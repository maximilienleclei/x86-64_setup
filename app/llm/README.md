# Local LLM profiles

`llm start` prepares missing model files, starts llama.cpp, and waits for a working local API. No boot startup is enabled. Everything runs as the user, not root.

The separate [Flash-Next IQ4_XS/MTP hardware trial](FLASH_NEXT_TRIAL.md) uses
both hosts' RAM and GPUs plus NVMe lookup-table loading. Its helper commands,
services, and API port are independent of the profiles below.
The opt-in [RPC host-stage prototype](stage_rpc/README.md) tests batching remote
graphs and keeping CPU/GPU tensor copies local to Legion.
The [hybrid placement experiment](HYBRID_PLACEMENT.md) tests GPU attention/shared
paths with routed experts in local RAM, while retaining IQ4_XS and 51,200 context.
The [Q4_K_XL comparison](Q4_K_XL_TRIAL.md) measures the larger quant on the same
hardware and context, including CPU weight paging and occupied-context speed.
The [latest tuning results and fast launch command](TUNING_2026_11_05.md) include
lossless transport, GPU power policy, MTP/CPU sweeps and live prefix reuse.

```sh
llm start desktop                     # IQ4_XS, 56K
llm start legion                      # IQ3_XXS, 40K
llm start dual                        # Unsloth Q6_K, 92K
llm start dual --model IQ4_XS         # ByteShape IQ4_XS, 248K
llm start desktop --cut-ctx 10k         # 56K - 10K = 46K
llm start legion --model IQ3_XS --cut-ctx 10k  # 32K - 10K = 22K
llm start dual --cut-ctx 32k            # 92K - 32K = 60K
llm profiles
llm status
llm stop
llm start dual --dry-run
```

K means 1,024 tokens. Context includes input and output. The remaining context must be at least 4,096 tokens and a multiple of 256. No automatic reduction or CPU transformer-layer fallback is allowed. On insufficient VRAM, startup fails and asks for a larger cut. The desktop server is monitored for AMD allocations spilling into system RAM; detected spill stops the server and is shown by `llm status`.

| Mode | Allowed models and measured ceilings | Default |
|---|---|---|
| Desktop | IQ3_XS 112K; IQ3_S 96K; IQ4_XS 56K | IQ4_XS |
| Legion | IQ3_XXS 40K; IQ3_XS 32K; IQ3_S 16K | IQ3_XXS |
| Dual | ByteShape IQ4_XS 248K; Unsloth UD-Q6_K 92K | UD-Q6_K |

All profiles use text only, MTP depth 2, Q8_0 main and draft cache, batch 256/microbatch 128 (UD-Q6_K: 128/64), flash attention, and one slot. Dual uses CUDA RPC on Legion and Vulkan on desktop, with a 50:50 layer split for IQ4_XS and 47:53 (Legion:desktop) for UD-Q6_K. These ceilings were measured on the RX 7800 XT 16GB desktop and RTX 5070 Ti Laptop 12GB Legion on 2026-09-23. Background GPU applications can reduce available capacity. They are tested limits under these settings, not guarantees of long-context reasoning quality or maximum capacity under other settings.

Only the hosts used by the current/previous profile need to be reachable during a switch. If a previous remote participant is offline, reconnect it before switching so the launcher can stop its managed services.

## Model files

On first use the launcher resolves the current Hugging Face artifact and records its revision, size and SHA-256 for verification and resumable downloads. Model artifacts are resolved independently of the pinned engine revision. Only the chosen model is fetched, only on the host that loads the GGUF. Dual downloads the selected IQ4_XS or UD-Q6_K model on desktop; Legion receives its tensors through RPC and does not download a separate GGUF.

ByteShape models live in `/home/max/app/llama.cpp/byteshape/`; Unsloth models live in `/home/max/app/llama.cpp/unsloth/`. Existing experiment files are reused after verification. Downloads resume from `.partial` files and are renamed only after checksum verification. Verified-file receipts include size, timestamps and inode so later starts avoid hashing unchanged multi-GB files. Corrupt existing files are preserved and reported, never overwritten or deleted silently.

A failed direct Legion download falls back to a transfer through desktop (which must be reachable over SSH when launching from Legion). A verified existing desktop copy can be streamed over SSH; otherwise the verified HTTP download is streamed through desktop to Legion without storing a new desktop GGUF. This preserves the desktop download exclusions even for Legion's IQ3_XXS. Interrupted transfers retain a resumable partial on Legion.

## Hosts and dependencies

The controller is configured for the `max` account and hostnames `desktop` and `legion`. Profiles name the Ethernet addresses 10.42.0.1 and 10.42.0.2. SSH uses the corresponding host alias with an explicit address override, batch authentication, and normal host-key checking. Remote hosts receive a small versioned controller bundle under `/home/max/app/llm/launchers/`; model weights are separate.

The repository package configuration installs the compiler, CMake, Ninja, Vulkan development packages on desktop, and CUDA on Legion. `profiles.json` pins llama.cpp to `4ceb1719101f32637b841206c172f3f058ffc182` (local source tag `tested-qwen38-dual`). Both hosts use this same revision. `llm start` checks the installed server binary’s reported commit on each participating host and rebuilds a missing or mismatched engine from that exact commit before starting inference. Matching builds are reused. `llm update` rebuilds that same pinned revision, not upstream HEAD; stop managed inference first. Changing the engine version requires an explicit change to `llama_revision` in the repository. `llm update --models` also refreshes model metadata; the next start downloads changed weights. Previous builds and replaced weights are retained for recovery. New upstream versions may require retesting the measured context ceilings.

### After wiping the machines

Provision each machine using its repository host configuration (hostnames `desktop` and `legion`). The app setup installs both launchers. For each machine alone, `llm start desktop` or `llm start legion` needs no peer. First startup needs Internet access for source and model downloads.

For dual operation, configure the direct Ethernet link once. Replace `INTERFACE` with the cable interface from `nmcli device status`. On desktop:

```sh
sudo nmcli connection add type ethernet ifname INTERFACE con-name llm-direct ipv4.method manual ipv4.addresses 10.42.0.1/24 ipv4.never-default yes ipv6.method disabled
sudo nmcli connection up llm-direct
```

On Legion use the same commands with `10.42.0.2/24`. Keep Internet connectivity on another interface. The direct link has no gateway or DNS server. These NetworkManager profiles persist across reboots.

Enable SSH on both hosts (`sudo systemctl enable --now sshd`). If `/home/max/.ssh/id_ed25519` is absent, generate it with `ssh-keygen -t ed25519 -f /home/max/.ssh/id_ed25519`. Never replace an existing key. Exchange public keys using `ssh-copy-id -i /home/max/.ssh/id_ed25519.pub max@10.42.0.2` from desktop and the equivalent command to `10.42.0.1` from Legion. Verify host-key fingerprints against `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` run locally on the other machine. After a wipe, remove only the peer's obsolete known-host entry after verifying its new fingerprint.

Check `ssh -o BatchMode=yes max@10.42.0.2 hostnamectl --static` from desktop and the reverse from Legion. No DNS aliases are required: the launcher supplies the Ethernet address. Public-key pairing is the only machine-specific trust step; private keys never belong in this repository.

## Processes, Pi and networking

Transient user services are named `arch-setup-llm-server`, `arch-setup-llm-rpc`, and `arch-setup-llm-tunnel`. `llm stop` stops only these units. Unmanaged listeners on required ports cause an explicit error; they are never killed. Switching waits up to five minutes for an existing managed generation to finish. Per-host locks prevent concurrent management operations.

The API is always available to the initiating host at `http://127.0.0.1:8080/`; an SSH tunnel is started when its server is remote. Dual's RPC listener is bound to Legion's Ethernet address on port 50052; use it only on the trusted direct link. RPC has no public authentication layer. The HTTP API remains loopback-only.

If Pi is installed on the initiating host, its local model display name and context limit are updated after a successful launch. The internal ID remains `qwen-desktop-legion` for compatibility with the existing gateway allowlist. Run `pi` in your project to bootstrap and launch Pi; see [Pi setup](../pi/README.md). Start a **new Pi session after switching profiles** because an existing process has already loaded its model configuration. The original Pi model configuration is backed up under `/home/max/app/llm/`.

Logs and active state live in `/home/max/app/llm/`. Use `llm status`, the `server.log`/`rpc.log`/`tunnel.log` files, or `journalctl --user -u arch-setup-llm-server` to troubleshoot. Existing model files and experimental launch scripts are not removed.

## Repository installation and tests

The app-wrapper setup installs `llm` in `/usr/local/bin/` and its Python controller, manifest and documentation in `/usr/local/lib/arch-setup-llm/`. For development, `python3 app/llm/llm.py ...` runs the same commands directly from the checkout.

```sh
python3 -m unittest discover -s tests -p test_llm.py -v
```

## Recovering after deleting application files

`/home/max/app` is disposable runtime storage, including downloaded models. The source of truth is this repository and the launchers installed by machine setup under `/usr/local/bin` and `/usr/local/lib`.

After deleting the LLM/Pi directories (or all of `/home/max/app`), run `llm start desktop`, `llm start legion`, or `llm start dual`, then `pi` in your project. The commands recreate missing directories, compile missing engines, resolve and download the selected model, and reconstruct Pi's runtime and default configuration. No files from prior experiments are needed. Internet access and the system packages installed by machine setup are required; dual additionally requires the documented Ethernet/SSH pairing.

Deleting runtime storage also deletes any sessions, local settings, logs and downloaded weights stored there. Recovery recreates defaults and downloads; it does not restore deleted personal state. After a complete OS reinstall, provision from this repository first so the launchers and system dependencies exist again. Nothing needs to be copied back from the old `/home/max/app`.

## Unsloth Q6 dual trial (2026-09-23)

**Stability update:** after the throughput sweep, a real Pi session crashed around 39K occupied tokens with Legion NVIDIA Xid 8 / CUDA launch timeout. Desktop subsequently lost RPC; no AMD spill shutdown was recorded. The Q6 preset now disables CUDA graphs via `GGML_CUDA_DISABLE_GRAPHS=1` as a diagnostic workaround. This is not yet a proven long-session fix. The throughput table below was measured with graphs enabled and must not be treated as measurements of the new setting.

`llm start dual --model UD-Q6_K` selects 94,208 tokens (92K), MTP depth 2, Q8_0 caches, batch 128/microbatch 64 and a 47:53 Legion:desktop split. The GGUF is 21.98 GB on disk and includes MTP weights. UD-Q6_K is the dual default; IQ4_XS remains available with `--model IQ4_XS`.

102,400 tokens with a 46:54 split and microbatch 128 passed startup but spilled 222 MiB on desktop around 57K occupied tokens; the residency guard stopped it. A 47:53 split with smaller batches did not retain the required Legion headroom at 102,400 or 98,304 tokens. The selected 94,208-token preset completed uncached synthetic repository prompts through 90,059 input tokens plus 256 generated tokens without spill. Minimum sampled free VRAM during the sweep was approximately 630 MiB on desktop and 299 MiB on Legion. All 66 layers were offloaded. This is a tested configuration, not proof of the maximum possible context across every allocation strategy.

| Document tokens | Whole-prompt reading, tok/s | Generation, tok/s |
|---:|---:|---:|
| 1,024 | 251 | 32.6 |
| 16,384 | 324 | 28.6 |
| 32,768 | 299 | 25.3 |
| 65,536 | 256 | 23.2 |
| 90,000 | 231 | 20.7 |

Each prompt adds 59 chat/instruction tokens; every response generated 256 tokens. Prompt caching and thinking were disabled for these measurements; temperature 0.6, seed 42. The short prompt was repeated with consistent results. Small requests have proportionally greater fixed overhead. During the 90K prefill, processing the latest text slowed from approximately 346 tok/s around 4–8K occupied tokens to 309 near 16K, 266 near 32K, 206 near 64K and 171 near 90K. Reading 90K from scratch took 390 seconds. These synthetic throughput measurements do not evaluate coding quality; MTP acceptance and real workload composition affect generation speed.

Raw measurements and the benchmark script are saved in `/home/max/app/llm/diagnostics/unsloth-q6-100k/` (disposable local diagnostics, despite the original trial directory name). Start a new Pi session after selecting this model. Legion's remaining headroom is narrow; additional GPU applications can require `--cut-ctx`.
