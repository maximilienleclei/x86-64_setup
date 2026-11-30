# Local inference on every machine

Local models run on desktop (AMD GPU, Vulkan), on Legion (NVIDIA GPU, CUDA), on
both joined by a direct Ethernet cable (the `legtop` target), and on their own on
the Deck (APU, Vulkan) and the MacBook (CPU only). Each machine offers one target:
the desktop offers legtop while the cable to Legion is plugged (the interface
holding its link address has carrier) and its own presets otherwise; Legion, the
Deck and the MacBook offer only their own. You use them through
Pi: selecting a preset in `/model` loads it, and closing the last Pi session stops
it ([Pi's README](../Pi/README.md)). The OpenAI-compatible API is always at
`http://127.0.0.1:8080/v1`.

## The controller

`llm.py` is the engine behind Pi. There is no `llm` shell command; for diagnostics
run it directly (or `python3 "app/Local AI/llm.py"` from the checkout):

```sh
LLM=/usr/local/lib/x86-64-setup-llm/llm.py
python3 $LLM profiles                          # every preset, fastest first per machine
python3 $LLM status                            # processes and GPU headroom on both hosts
python3 $LLM start 27b-iq3xs-84k --dry-run    # resolved settings, starts nothing
python3 $LLM start 27b-iq3xs-84k              # what Pi's /model does
python3 $LLM stop
python3 $LLM update                           # rebuild the pinned engine
```

## Presets

A preset name (`<model>-<context>k`, the machine's current target implied) fixes the machine, model, quantization,
context, MTP depth and tensor placement together; it is the only way to choose any
of them. There is no default preset. Names are case insensitive and the `k` suffix
is optional. K is 1,024 tokens, shared by input and output.

| Target | Model | Contexts | MTP | Coding tok/s |
| --- | --- | --- | --- | --- |
| desktop | `27b-iq3xs` | 112K, 84K, 56K | 4, 4, 4 | 74.3, 74.0, 74.2 |
| desktop | `27b-iq3s` | 96K, 72K, 48K | 2, 2, 2 | 69.1, 69.1, 69.1 |
| desktop | `27b-iq4` | 56K, 42K | 2, 3 | 58.7, 67.0 |
| desktop | `flash-q2` | 256K, 192K, 128K | 4, 6, 6 | 17.0, 21.3, 24.7 |
| desktop | `flash-iq2` | 50K | 4 | 15.8 |
| legion | `27b-iq3xxs` | 40K, 30K | 2, 2 | 39.5, 48.8 |
| legion | `27b-iq3xs` | 32K, 24K | 8, 8 | 42.9, 48.7 |
| legion | `27b-iq3s` | 16K, 12K | 8, 8 | 44.1, 46.5 |
| legion | `flash-iq1` | 96K, 64K, 50K | 3, 2, 3 | 14.8, 14.9, 18.6 |
| legtop | `27b-q6` | 92K, 69K, 46K | 4, 6, 6 | 49.6, 54.3, 54.5 |
| legtop | `flash-iq4` | 192K, 128K, 64K | 6, 6, 6 | 25.3, 27.8, 26.9 |
| legtop | `flash-q4` | 100K | 3 | 13.8 at 100K occupied; 17.1 warm at 4K |
| deck | `qwen-4b` | 64K | – | 18.6 with 8K occupied |
| deck | `qwen-9b` | 64K | – | 11.4 with 8K occupied |
| macbook | `qwen-4b` | 16K | – | 4.5; 3.0–3.7 with 4K occupied |

`27b` is Qwen 27B (dense); `flash` is Qwen3.8-Flash-Next (MoE). Quantizations:
`flash-q2` Q2_0, `flash-iq2` IQ2_XS, `flash-iq1` IQ1_S, `flash-iq4` IQ4_XS,
`flash-q4` Q4_K_XL. `qwen-4b` and `qwen-9b` are Qwen3.5 4B and 9B (dense, Q4_K_M).

The Deck and the MacBook are slower by nature, and below the 10 tok/s floor of the
others where noted; they passed the same coding, shell, tool-call and cache checks.
On the MacBook, prefill is ~13 tok/s: a fresh Pi session's first message takes
minutes, follow-ups reuse the cache. Measurements and rejected models (Inkling 2
Mini, Gemma 4 E4B): [the small-machine report](../../docs/llm-trials/SMALL_HOSTS_2026_11_29.md).

Speeds are harmonic means of decode speed over short coding/edit conversations,
with the whole context allocated but mostly empty: a filled window is slower.
Each preset (except `flash-q4`, see below) passed coding, shell, tool-call and
prefix-cache checks and the 10 tok/s floor. Each context has its own measured
placement and MTP; smaller windows can be faster. Only passing sizes are listed;
retired models stay on disk. Details and rejected settings:
[the rollout report](../../docs/llm-trials/ROLLOUT_2026_11_07.md); memory per preset:
[memory observations](../../docs/llm-trials/MEMORY_PROFILES_2026_11_07.md).

## Memory headroom

A preset must leave this free after warm-up, so the desktop's apps keep running
(nothing is killed, and later app growth is not reserved against):

- standalone: 896 MiB VRAM and 3 GiB available RAM per host;
- the Deck and the MacBook share one memory between CPU and GPU, so only RAM is
  checked, with smaller reserves set by the user: 1.5 GiB on the Deck, 1 GiB on the
  MacBook (8 GB);
- legtop `27b-q6` and `flash-iq4`: 768 MiB VRAM on desktop, 256 MiB on Legion, 3 GiB
  RAM on both; Flash presets also budget prefill workspace at startup;
- legtop `flash-q4` (the restored November 5 setup: MTP3, F16 draft cache,
  microbatch 256, CPU down projections 29 and 30 on desktop): 256 MiB raw VRAM per
  host, RAM-backed Vulkan allocations allowed, 3 GiB RAM on desktop and 1 GiB on
  Legion. It is exempt from the short-task qualification at the user's request.

Flash's routed experts and the lazily fetched token embeddings live in VRAM, RAM
and NVMe-backed pages: "available RAM" includes reclaimable weight cache, so other
apps can evict it and cause SSD reads. The largest retained legtop IQ4_XS preset
is 192K (a filled 256K fell below the RAM reserve).

## Engine, files and caching

- Flash-Next: Daniel Han's `qwen4exp/mtp` llama.cpp revision
  `6fcaa16f4b360649933a54d1f91ad40ed35c0e11` plus this repository's RPC stage patch
  (`stage_rpc/`, wire protocol 78, LZ4 compression of stage packets: +21% code
  decode in its short legtop Q4 test, [report](../../docs/llm-trials/STAGE_RPC_LOSSLESS_TRANSPORT.md)).
  Shared Q4_K_M MTP, Q8 main KV, one slot, two recurrent context checkpoints. The
  AMD high-performance power policy is set while it runs and restored after.
- 27B: upstream llama.cpp `4ceb1719101f32637b841206c172f3f058ffc182`.
- Deck and MacBook: upstream llama.cpp v1.1.0 (`074f1f3f730c1d17f34645d62c1859c74bedbdd8`),
  pinned per host in `profiles.json` (`hosts.<host>.llama_revision`); Vulkan on the
  Deck, a CPU-only build on the MacBook. No MTP drafting: the Qwen3.5 repositories
  have no separate MTP file, and it was not tried.
- Files: Flash-Next GGUFs, download receipts and runtime under
  `/home/max/app/Local AI/flash-next`; 27B files under `/home/max/app/Local AI/llama.cpp`.
  Every file is pinned in `profiles.json` (Hugging Face revision, size and SHA-256) to
  the one that was measured, so an upstream re-upload changes nothing until it is
  measured and pinned.
  Shards are SHA-256 verified on the server host; the peer receives its tensors over
  RPC and caches them on disk across starts. Missing artifacts are built or
  downloaded at the next start (first start needs Internet); verified ones are reused.
- Caching: a live conversation reuses its KV, recurrent and MTP state, and context
  checkpoints allow editing near the end of a prefix. The global slot RAM pool is
  off (`--cache-ram 0`) to spare app RAM. Switching or stopping a model discards
  live KV; Pi's saved history is simply reprocessed.

## Hosts, network and services

Desktop is `10.42.0.1`, Legion `10.42.0.2`, both as `max` over SSH; legtop uses RPC
port 50053 (the 27B RPC 50052). A switch only needs the hosts of the old and new
preset. It waits for running generations, locks those hosts, and stops its own
services; an unmanaged process on a needed port is refused, never killed. A failed
start cleans up and leaves Pi's configuration unchanged.

Services: `x86-64-setup-llm-server`, `x86-64-setup-llm-rpc`, and
`x86-64-setup-llm-tunnel` (keeps port 8080 local when the server is the other host).
The server registers every preset as the model ID `qwen-desktop-legion`. State and
logs are under `/home/max/app/Local AI`.

Before loading on Legion, the launcher gives its GPU up to 60 s to reach runtime
idle under the existing power policy, then continues anyway. Flash startup warms a
full prefill batch before checking the reserves.

### After wiping the machines

Each machine alone (`desktop-…`, `legion-…`, `deck-…`, `macbook-…` presets) needs
nothing more than its host configuration. For legtop, once per machine:

1. Direct link (replace `INTERFACE` with the cable's, from `nmcli device status`;
   use `10.42.0.2/24` on Legion). Internet stays on another interface.

   ```sh
   sudo nmcli connection add type ethernet ifname INTERFACE con-name llm-direct ipv4.method manual ipv4.addresses 10.42.0.1/24 ipv4.never-default yes ipv6.method disabled
   sudo nmcli connection up llm-direct
   ```

2. SSH: `sudo systemctl enable --now sshd`. If `/home/max/.ssh/id_ed25519` is missing,
   create it (`ssh-keygen -t ed25519 -f /home/max/.ssh/id_ed25519`; never replace an
   existing key). Run `ssh-copy-id -i /home/max/.ssh/id_ed25519.pub max@10.42.0.2` from
   desktop and the reverse from Legion, checking the fingerprint against
   `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the other machine. After a
   wipe, remove only the peer's old known-hosts entry, once its new fingerprint is
   verified.
3. Check: `ssh -o BatchMode=yes max@10.42.0.2 hostnamectl --static` from desktop, and
   the reverse.

## Installation and tests

Machine setup installs the controller and its assets under
`/usr/local/lib/x86-64-setup-llm` (`step/na_setup_app_wrappers.py`).

```sh
python3 -m unittest discover -s tests -p test_llm.py -v
```

Measurement reports are in [`docs/llm-trials/`](../../docs/llm-trials/), among them
[tuning](../../docs/llm-trials/TUNING_2026_11_05.md),
[occupied XL 100K](../../docs/llm-trials/XL_100K_TRIAL.md),
[light occupancy at 100K](../../docs/llm-trials/100K_LIGHT_TRIAL.md) and
[CPU weight residency](../../docs/llm-trials/XL_RESIDENCY_TRIAL.md). The MTP sweep
and tuning queue that produced the presets were removed on 2026-11-29 (git history
has them).
