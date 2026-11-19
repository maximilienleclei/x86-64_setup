# Local inference on desktop and Legion

> The `llm` shell command is gone. Pi loads a preset when you select it in `/model` and stops it when the
> last local session closes (see `app/pi/README.md`). Commands below show what each operation does; run them
> as `python3 /usr/local/lib/x86-64-setup-llm/llm.py ...`.

`llm start legtop-flash-q4-100k` runs Qwen3.8-Flash-Next across desktop and Legion.
This selects the restored Q4_K_XL 100K / MTP3 setup. The API is `http://127.0.0.1:8080/v1`.

`llm profiles` lists one selectable model/context preset per line, with its
own MTP depth and recorded tok/s, such as `desktop-27b-iq3xs-84k`. Every launch
requires an explicit preset; no default model is configured. The `k` suffix is
canonical; the same names without it are
also accepted.
The aligned `tok/s`, `name`, and `mtp` columns show approximate whole-number
speeds (e.g. `~74`) first, sorted fastest to slowest within each machine.
Missing speed measurements display `?`.
Unmeasured presets appear last; XL is sorted by its warm smoke speed.
Most speeds are harmonic means over short coding/edit responses. Restored XL
shows its warm smoke measurement as a single rate. These are not live or
filled-window speed guarantees. [Memory observations for every preset](MEMORY_PROFILES.md)
separate measured system GPU usage from available RAM and explain file-cache accounting.

```sh
llm profiles
llm start legtop-flash-q4-100k
llm start legtop-flash-iq4-64k
llm start legtop-27b-q6-46k
llm start desktop-27b-iq3xs-112k
llm start desktop-flash-iq2-50k
llm start legion-27b-iq3xxs-40k
llm start legion-flash-iq1-50k
llm status
llm stop
llm start legtop-flash-q4-100k --dry-run
```

| Target | Model | Context presets | MTP by preset | Coding tok/s by preset |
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
| legtop | `flash-q4` | 100K | 3 | Historical: 13.8 at 100K occupied; 17.1 warm at 4K |
| legtop | `27b-q6` | 92K, 69K, 46K | 4, 6, 6 | 49.6, 54.3, 54.5 |
| legtop | `flash-iq4` | 192K, 128K, 64K | 6, 6, 6 | 25.3, 27.8, 26.9 |

K means 1,024 tokens, including input and output. Use a complete
name from `llm profiles`, e.g. `llm start desktop-27b-iq3xs-84k`.
Machine names alone are rejected; each launch requires a full preset name.
The full preset name selects the machine, model, context and tuning together.
Separate `--model` and `--context` flags, percentage aliases, arbitrary sizes
and `--cut-ctx` are unavailable.
Friendly names are case insensitive;
`legtop` is the sole combined-machine target name.

These figures are harmonic means of coding/edit decode speeds over two short
representative conversations,
with the complete context allocation present. They are not predictions of speed
at a filled window. The tuned presets other than the explicitly restored XL passed executable coding and shell
checks, a structured tool call, live prefix-cache reuse, and the measured
10 coding tok/s floor. Runtime speed varies with prompt, output, app memory,
and reclaimable weight-cache residency. See [the rollout report](ROLLOUT.md)
for rejected settings and occupied-context evidence.

## Context and application headroom

Standalone modes reserve **896 MiB VRAM and 3 GiB available RAM per host**
after warm-up. Tuned legtop IQ4_XS and 27B permit **768 MiB free Desktop VRAM** and
**256 MiB free VRAM on Legion**, as requested for Desktop-driven use.
Both machines still require 3 GiB available RAM. Flash presets can require extra startup RAM for prefill workspace.
Each context has its own measured expert/FFN placement and MTP settings.
Smaller windows can run faster; they do not simply reuse the largest placement.
Desktop's apps stay running. Legion's Apollo remains stopped at the user's
request. These checks provide headroom at launch rather than reserving memory
against future application growth.

**Restored XL exception:** `flash-q4` uses the November 5 placement at 100K,
MTP3, F16 draft cache and microbatch 256. CPU down projections 29 and 30
execute on Desktop to recover Legion RAM under its current background load. It permits 256 MiB free VRAM on
each host, 3 GiB available Desktop RAM and 1 GiB available Legion RAM,
without the additional prefill RAM allowance. XL also permits RAM-backed
Vulkan GPU allocations; its GPU margin uses raw free VRAM. This explicitly restores the
older, tighter memory regime; its historical measured Legion RAM margin
was about 1.4–2 GiB. This model is exempt from the overnight strict short-task
qualification at the user’s request. IQ4_XS and 27B keep their tuned policies.

The largest retained combined IQ4_XS preset is **192K**. The older filled-256K
experiment fell below the RAM reserve; it is not a full-window qualification
of these placements. Q4_K_XL uses its separately documented historical 100K configuration. These are the largest retained tested presets, not a proof
that a larger allocation cannot be mapped.

Desktop `flash-q2` means Q2_0 and `flash-iq2` means IQ2_XS. Legion `flash-iq1` means IQ1_S. Its current qualifying sizes are listed above.
Only passing sizes are exposed. Models remain on disk when an option is retired.

Routed expert weights and the active, lazily fetched per-layer token-embedding
lookup use CPU RAM and NVMe-backed pages as well as VRAM. Successful mmap does
not mean all weights reside in RAM+VRAM. Available RAM includes reclaimable
weight-file cache; other apps can evict those pages and increase SSD reads.

## Engine, files and caching

Flash-Next uses the pinned Daniel Han `qwen4exp/mtp` revision
`6fcaa16f4b360649933a54d1f91ad40ed35c0e11` plus the recorded protocol-78 RPC
stage patch. Both sides are verified against the build receipt. It uses shared
Q4_K_M MTP at the selected preset depth, Q8 main KV, one slot, two recurrent context checkpoints,
lossless RPC compression and stock AMD high performance policy while running.
The previous AMD policy is restored when its service exits. The independent
27B engine remains pinned to `4ceb1719101f32637b841206c172f3f058ffc182`.

GGUFs, verified download receipts and the Flash-Next runtime live under
`/home/max/app/llm/flash-next`. The selected model shards are downloaded and
SHA-256 verified on the server host; the peer receives assigned tensors via
RPC. Transfers are cached on the worker's disk for reuse across starts. The
old 27B artifacts remain under `/home/max/app/llama.cpp`.

Live conversation prefixes reuse their KV/recurrent/MTP state. Context
checkpoints support editing a follow-up near the end of a prefix. This is
separate from the RPC weight-file cache and the disabled global slot RAM pool
(`--cache-ram 0`). Switching models or stopping inference discards live KV;
Pi's saved conversation history can be reprocessed in a new session. Disk KV
restoration is not claimed for incomplete target-only state files.

## Hosts and network

The controller uses the `max` account, desktop `10.42.0.1` (AMD Vulkan) and
Legion `10.42.0.2` (NVIDIA CUDA). Only the hosts used by the current or previous
profile need to be reachable during a switch. The launcher waits for active
generations, locks participating hosts and stops its managed services before
switching. Unmanaged required-port listeners are rejected rather than killed.
Flash-Next legtop uses RPC port 50053; the old 27B RPC uses 50052.

### After wiping the machines

Provision each machine using its repository host configuration (hostnames `desktop` and `legion`). The app setup installs both launchers. For each machine alone, `llm start desktop-27b-iq3xs-112k` or `llm start legion-27b-iq3xxs-40k` needs no peer. First startup needs Internet access for source and model downloads.

For legtop operation, configure the direct Ethernet link once. Replace `INTERFACE` with the cable interface from `nmcli device status`. On desktop:

```sh
sudo nmcli connection add type ethernet ifname INTERFACE con-name llm-direct ipv4.method manual ipv4.addresses 10.42.0.1/24 ipv4.never-default yes ipv6.method disabled
sudo nmcli connection up llm-direct
```

On Legion use the same commands with `10.42.0.2/24`. Keep Internet connectivity on another interface. The direct link has no gateway or DNS server. These NetworkManager profiles persist across reboots.

Enable SSH on both hosts (`sudo systemctl enable --now sshd`). If `/home/max/.ssh/id_ed25519` is absent, generate it with `ssh-keygen -t ed25519 -f /home/max/.ssh/id_ed25519`. Never replace an existing key. Exchange public keys using `ssh-copy-id -i /home/max/.ssh/id_ed25519.pub max@10.42.0.2` from desktop and the equivalent command to `10.42.0.1` from Legion. Verify host-key fingerprints against `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` run locally on the other machine. After a wipe, remove only the peer's obsolete known-host entry after verifying its new fingerprint.

Check `ssh -o BatchMode=yes max@10.42.0.2 hostnamectl --static` from desktop and the reverse from Legion. No DNS aliases are required: the launcher supplies the Ethernet address. Public-key pairing is the only machine-specific trust step; private keys never belong in this repository.

## Processes, Pi and diagnostics

Services are `x86-64-setup-llm-server`, `x86-64-setup-llm-rpc` and
`x86-64-setup-llm-tunnel`. Client-host tunnels preserve the local port-8080 API
when the server is elsewhere. A legtop start also retires owned disposable
Flash-Next trial services on 8081/50053 after waiting for their requests.

The internal model ID remains `qwen-desktop-legion`. Start a new Pi session
after switching profiles. See [Pi setup](../pi/README.md). Active state and
logs live under `/home/max/app/llm`; `llm status` reports both hosts and GPU
headroom. Failed launches clean up participants and do not publish a new Pi
configuration.

## Installation and verification

Machine setup installs the controller and supporting source assets under
`/usr/local/lib/x86-64-setup-llm`, with `/usr/local/bin/llm` as its launcher.
`python3 app/llm/llm.py` runs the same controller from the checkout. Missing
artifacts are prepared using pinned source/model revisions; existing verified
builds are reused. Personal sessions deleted from runtime storage are not
recoverable by reinstalling software.

```sh
python3 -m unittest discover -s tests -p test_llm.py -v
```

Measurement reports: [tuning](../../docs/llm-trials/TUNING_2026_11_05.md), [occupied XL 100K](../../docs/llm-trials/XL_100K_TRIAL.md),
[light occupancy with 100K allocated](../../docs/llm-trials/100K_LIGHT_TRIAL.md), and
[CPU weight residency](../../docs/llm-trials/XL_RESIDENCY_TRIAL.md).

Current rollout measurements and limits: [ROLLOUT.md](ROLLOUT.md).

## Coding/Linux MTP experiments

`python3 app/llm/mtp_sweep.py` runs the configured targets serially and restores
the original active profile in a `finally` block. It changes managed model
services while testing. Results and the saved profile are under
`/home/max/app/llm/mtp-sweep`; completed experiment files are reused on resume.
Use `--profile legtop/flash-q4` to limit the target, `--depths 3,2,4,5,6,1`
to set the screening order, and `--phase short`, `confidence`, or `occupied`
to run a stage. The default runs all three stages across all configured models.

The screen measures two repetitions of Python implementation/editing, Bash
file selection, a structured tool call and a cached tool follow-up. Generated
code runs in an isolated network namespace against read-only fixtures. Version
2 permits one check-driven correction per generated artifact, preserves both
answers and counts the correction's full latency in task time. The version 1
reports used first-attempt validation. Current version 5 allows complete coding,
editing and tool responses and explicitly asks the shell task to sort basenames. A failed correction, truncated answer
or detected server error excludes a setting
from the task-time ranking. Finalists are tested at 8K and up to 32K occupied
context; these are not full-window capacity tests. Raw responses retain
streaming time to first output, elapsed time, server timings/draft acceptance,
and NVIDIA clock/power samples. These tasks are a focused regression workload,
not a broad model-quality evaluation. The sweep records temporary depth/confidence overrides; qualified settings
are promoted explicitly into the preset manifest.

The preset queue stops a candidate after a code/edit generation falls below
10 tok/s. An incomplete suite cannot qualify for the task-time ranking.

Flash-Next startup warms a complete prefill batch before checking reserves.
Before Legion model loads, the launcher allows up to 60 seconds for existing
automatic GPU runtime power management to idle the device. It retains the
existing power policy and continues if another app keeps the GPU busy.

### Preset tuning queue

`python3 app/llm/preset_tune_queue.py` consumes JSON jobs from
`/home/max/app/llm/preset-tuning/queue`, saving reports to `results` and
moving completed jobs to `processed`. It restores the previous profile when
the queue has been empty for 60 seconds. Jobs specify `label`, `mode`,
`model`, `context` and `phase`: `allocation` checks startup/headroom,
`screen` runs one task repetition, and other phases run two. `occupied`
sets the initial repository-prefix size. Leave at least 4K tokens for two
repetitions of the growing conversation.

Private jobs can override placement, MTP depth/confidence, threads and
draft-cache precision. `cpu_ffn_layers` permits explicit 27B feed-forward
weights on CPU while retaining GPU attention. This is an experimental
placement option, not an automatic fallback. Each job requires at least
896 MiB VRAM and 3 GiB available RAM at startup (768 MiB Desktop / 256 MiB Legion VRAM for legtop). A standalone Flash capacity
trial can use `capacity_trial: true` to investigate contexts beyond the
provisional public ceiling, up to the model's native 256K limit. These
experiments do not expose arbitrary contexts in the user-facing CLI.

For standalone Legion jobs, `native_client: true` runs the benchmark on
Legion itself and copies its report back, avoiding a desktop API tunnel.
It uses an immutable source snapshot and stops the native test services
after the job. Jobs remain serial across both machines.

Loading/warm-up NVIDIA telemetry is streamed to each job's
`startup-gpu.jsonl`. A failed run preserves server/worker log tails, checks
CUDA availability, and halts the queue if the device is unavailable.
It does not automatically reset or reboot a GPU. See the
[PMU investigation](../../docs/llm-trials/LEGION_PMU_INVESTIGATION.md) and
[Legion AC power policy](../../config/legion/README.md).

Occupied suites use one append-only conversation with a stable tool schema.
The earlier branching workload could evict the recurrent checkpoint needed
to return to the shared prefix, causing full prompt reprocessing despite
identical prefix text. Follow-ups now require at least 90% prefix reuse;
a miss stops the suite immediately after that response. Cache validity,
all output validators, and at least 10 tok/s on every code/edit response
are required for a passing report. A passing short screen alone does not
qualify a model/context at full occupancy. Production preset tuning belongs
in the manifest's per-model/per-context `context_tuning` records only after
the corresponding measurements have been reviewed.

Combined Flash placements can move individual CPU down projections between
hosts using `local_expert_down_layers` and `remote_expert_down_layers`.
The layer must already have its down projection on CPU; its gate/up weights
and attention stay on their assigned GPUs. This permits finer RAM balancing
than relocating a complete expert layer.

The Flash placement `layer_boundary` sets the attention/shared layer boundary
(default 25). GPU expert ranges and CPU ownership follow the same boundary.
Dense legtop presets can select a context-specific `tensor_split`. Both controls
let placement searches account for the different GPU capacities.
