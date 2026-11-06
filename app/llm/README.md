# Local inference on desktop and Legion

`llm start legtop` runs Qwen3.8-Flash-Next across desktop and Legion, using
Q4_K_XL by default. It exposes the API at `http://127.0.0.1:8080/v1` and updates
Pi's local model context and display name.

```sh
llm start legtop                         # Flash-Next Q4_K_XL
llm start legtop --model flash-iq4           # Smaller Flash-Next quant
llm start legtop --model 27b-q6              # Old Qwen3.8-27B UD-Q6_K, 92K default
llm start legtop --context 128k           # 131,072 input/output tokens
llm start legtop --model flash-iq4 --context 64k
llm start desktop                       # Original single-host 27B IQ4_XS
llm start legion                        # Original single-host 27B IQ3_XXS
llm start desktop --model flash-q2      # Standalone Flash-Next, 50K and MTP3
llm start legion --model flash-q2       # Native CUDA; no RPC peer needed
llm profiles
llm status                              # VRAM and NVIDIA clock-limit diagnostics
llm stop
llm start legtop --dry-run
```

Model names include the family, so they have the same meaning on every target:

| `--model` | Model | Targets |
| --- | --- | --- |
| `flash-q4` | Flash-Next Q4_K_XL | legtop (default) |
| `flash-iq4` | Flash-Next IQ4_XS | legtop |
| `flash-q2` | Flash-Next Q2_0 | desktop, legion |
| `27b-q6` | Qwen3.8-27B UD-Q6_K | legtop |
| `27b-iq4` | Qwen3.8-27B IQ4_XS | desktop (default) |
| `27b-iq3xs` | Qwen3.8-27B IQ3_XS | desktop, legion |
| `27b-iq3s` | Qwen3.8-27B IQ3_S | desktop, legion |
| `27b-iq3xxs` | Qwen3.8-27B IQ3_XXS | legion (default) |

Names are case-insensitive. Previous quant-only names remain accepted for
existing scripts; prefer the family-qualified names above. Defaults, placement,
and context limits are unchanged.

K means 1,024 tokens. Context includes input and output. `--context` selects
a fixed preset; arbitrary sizes and `--cut-ctx` are no longer accepted.
Legtop Flash-Next offers **256K, 192K, 128K, and 64K**; `27b-q6` offers
92K, 69K, and 46K. Legion's old 27B presets are 40K/30K, 32K/24K, and 16K/12K.
Desktop's old 27B presets are 112K/84K/56K, 96K/72K/48K, and 56K/42K.
`llm profiles` lists choices per model. Percentage aliases (`--context 75%`)
are accepted only when the corresponding size is a listed preset. Fractional
K values such as `37.5k` are supported for exact preset sizes.

Standalone Flash-Next bounds are being measured separately per machine; their
interim presets use the earlier verified 50K capacity with 75%/50% options.
The final upper bound must preserve application headroom and sustain at least
10 coding tok/s. That speed floor also applies to the final selection of the
other tuned presets. Existing placements are candidates, not performance-optimal
claims; requested sizes may be excluded if they cannot qualify. No automatic
quant or context fallback is applied.

## Context and application headroom

Both Flash-Next options target the native **262,144-token** context limit.
They reserve at least **1,024 MiB GPU memory and 3,072 MiB available RAM on each
participating host after startup warm-up**. Capacity probes have passed the
XL allocation/short-generation checks with these margins. The occupied-context
validation record is separate: the earlier trials exercised 100K, and the
native-window occupied tests are recorded as they complete. The setup does not
use RoPE scaling to claim a larger-than-native context.

Smaller context budgets reuse the same placement and gain memory headroom.
Aggressive smaller-window placements remain deferred until verified. Routed
experts use CPU RAM and file-backed NVMe pages, preserving capacity at a speed cost.
RAM availability includes reclaimable file-backed weight pages; application
RAM usage can therefore increase model paging. GPU free space is a startup
margin, not a hard reservation against arbitrary future application usage.
Brave and Apollo are not stopped by this launcher.

Presets can also budget additional RAM for workspace that grows during a
long cold prefill. Startup requires that workspace budget above the 3 GiB
application reserve, so it can be consumed without spending the app margin.
This is distinct from reclaimable model weight pages.

The old 27B Q6 option defaults to its measured 92K ceiling. Startup still checks
application headroom; use a smaller explicit context if needed. The original single-host 27B modes retain their existing
models and ceilings. `llm profiles` lists all configured options.

## Standalone Flash-Next

`flash-q2` selects the measured standalone quant for that machine at 51,200
tokens. Both machines currently select verified Q2_0. The original standalone 27B defaults remain available. Standalone
Flash-Next runs GPU attention/shared weights and MTP locally, with most routed
experts on CPU and file-backed NVMe pages. The native CUDA and Vulkan builds
verify local receipts and do not contact the other machine during inference.
The first setup can download directly; Legion can also receive SHA-256 verified
shards through desktop if its download fails. `llm profiles` prints the chosen
quant. See the rollout report for measured paging and speed; mapping a model
successfully does not imply that all computational weights stay resident.

## Engine, files and caching

Flash-Next uses the pinned Daniel Han `qwen4exp/mtp` revision
`6fcaa16f4b360649933a54d1f91ad40ed35c0e11` plus the recorded protocol-78 RPC
stage patch. Both sides are verified against the build receipt. It uses shared
Q4_K_M MTP at depth 3, Q8 main KV, one slot, two recurrent context checkpoints,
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

Provision each machine using its repository host configuration (hostnames `desktop` and `legion`). The app setup installs both launchers. For each machine alone, `llm start desktop` or `llm start legion` needs no peer. First startup needs Internet access for source and model downloads.

For legtop operation, configure the direct Ethernet link once. Replace `INTERFACE` with the cable interface from `nmcli device status`. On desktop:

```sh
sudo nmcli connection add type ethernet ifname INTERFACE con-name llm-direct ipv4.method manual ipv4.addresses 10.42.0.1/24 ipv4.never-default yes ipv6.method disabled
sudo nmcli connection up llm-direct
```

On Legion use the same commands with `10.42.0.2/24`. Keep Internet connectivity on another interface. The direct link has no gateway or DNS server. These NetworkManager profiles persist across reboots.

Enable SSH on both hosts (`sudo systemctl enable --now sshd`). If `/home/max/.ssh/id_ed25519` is absent, generate it with `ssh-keygen -t ed25519 -f /home/max/.ssh/id_ed25519`. Never replace an existing key. Exchange public keys using `ssh-copy-id -i /home/max/.ssh/id_ed25519.pub max@10.42.0.2` from desktop and the equivalent command to `10.42.0.1` from Legion. Verify host-key fingerprints against `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` run locally on the other machine. After a wipe, remove only the peer's obsolete known-host entry after verifying its new fingerprint.

Check `ssh -o BatchMode=yes max@10.42.0.2 hostnamectl --static` from desktop and the reverse from Legion. No DNS aliases are required: the launcher supplies the Ethernet address. Public-key pairing is the only machine-specific trust step; private keys never belong in this repository.

## Processes, Pi and diagnostics

Services are `arch-setup-llm-server`, `arch-setup-llm-rpc` and
`arch-setup-llm-tunnel`. Client-host tunnels preserve the local port-8080 API
when the server is elsewhere. A legtop start also retires owned disposable
Flash-Next trial services on 8081/50053 after waiting for their requests.

The internal model ID remains `qwen-desktop-legion`. Start a new Pi session
after switching profiles. See [Pi setup](../pi/README.md). Active state and
logs live under `/home/max/app/llm`; `llm status` reports both hosts and GPU
headroom. Failed launches clean up participants and do not publish a new Pi
configuration.

## Installation and verification

Machine setup installs the controller and supporting source assets under
`/usr/local/lib/arch-setup-llm`, with `/usr/local/bin/llm` as its launcher.
`python3 app/llm/llm.py` runs the same controller from the checkout. Missing
artifacts are prepared using pinned source/model revisions; existing verified
builds are reused. Personal sessions deleted from runtime storage are not
recoverable by reinstalling software.

```sh
python3 -m unittest discover -s tests -p test_llm.py -v
```

Measurement reports: [tuning](TUNING_2026_11_05.md), [occupied XL 100K](XL_100K_TRIAL.md),
[light occupancy with 100K allocated](100K_LIGHT_TRIAL.md), and
[CPU weight residency](XL_RESIDENCY_TRIAL.md).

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
reports used first-attempt validation. A failed correction, truncated answer
or detected server error excludes a setting
from the task-time ranking. Finalists are tested at 8K and up to 32K occupied
context; these are not full-window capacity tests. Raw responses retain
streaming time to first output, elapsed time, server timings/draft acceptance,
and NVIDIA clock/power samples. These tasks are a focused regression workload,
not a broad model-quality evaluation. Model defaults remain unchanged by the
sweep; profile records carry temporary depth/confidence overrides to the
normal server command builders.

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
1 GiB VRAM and 3 GiB available RAM at startup. A standalone Flash capacity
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
[PMU investigation](LEGION_PMU_INVESTIGATION.md) and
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
