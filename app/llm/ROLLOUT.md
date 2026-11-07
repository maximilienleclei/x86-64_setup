# Local inference placement tuning — November 7, 2026

These are the best passing configurations in a bounded search on the existing
Desktop/Legion hardware. Each context has its own measured placement and MTP
settings. This is not a claim of a global optimum. The overnight search selected IQ4_XS under its stricter requirements.
The user subsequently requested restoration of the historical XL setup;
that restoration is described at the end of this report.

| Target | Model option | Context presets | MTP by preset | Coding tok/s by preset |
| --- | --- | --- | --- | --- |
| desktop | `27b-iq3xs` | 112K, 84K, 56K | 4, 4, 4 | 74.3, 74.0, 74.2 |
| desktop | `27b-iq3s` | 96K, 72K, 48K | 2, 2, 2 | 69.1, 69.1, 69.1 |
| desktop | `27b-iq4` (default) | 56K, 42K | 2, 3 | 58.7, 67.0 |
| desktop | `flash-q2` | 256K, 192K, 128K | 4, 6, 6 | 17.0, 21.3, 24.7 |
| desktop | `flash-iq2` | 50K | 4 | 15.8 |
| legion | `27b-iq3xxs` (default) | 40K, 30K | 2, 2 | 39.5, 48.8 |
| legion | `27b-iq3xs` | 32K, 24K | 8, 8 | 42.9, 48.7 |
| legion | `27b-iq3s` | 16K, 12K | 8, 8 | 44.1, 46.5 |
| legion | `flash-iq1` | 96K, 64K, 50K | 3, 2, 3 | 14.8, 14.9, 18.6 |
| legtop | `27b-q6` | 92K, 69K, 46K | 4, 6, 6 | 49.6, 54.3, 54.5 |
| legtop | `flash-iq4` (default) | 192K, 128K, 64K | 6, 6, 6 | 25.3, 27.8, 26.9 |

K is 1,024 tokens, shared by input and output. Values in the last two columns
follow the order of the context presets. Coding tok/s is the harmonic mean
of code/edit decode speeds, including any permitted correction attempts.
These are short-conversation measurements with the entire context allocated;
they do not predict speed at a filled window.

## What changed

Desktop's IQ3_XS and IQ3_S presets now keep all dense FFNs on GPU. The 56K
IQ4_XS preset needs only its final FFN on CPU, with a smaller microbatch; the
42K preset keeps all FFNs on GPU. This removes much of the earlier CPU
bottleneck. IQ3_XS uses MTP4, IQ3_S MTP2, and IQ4_XS MTP2/MTP3 by context.

Legion's XXS presets use MTP2 with fewer CPU FFNs. Its XS/S presets benefited
from MTP8 even when the larger draft workspace required more CPU FFNs.
The complete coding/tool/cache suites, rather than draft acceptance alone,
determine which settings qualify.

Combined Q6 keeps all dense FFNs on GPU. At 92K it uses a 45,55 tensor split
and MTP4; the lower windows use 47,53 and MTP6. The device order is Legion
first, Desktop second, so the 16 GiB Desktop receives the larger share.
Combined Flash uses Desktop first; its expert-placement counts must not be
interpreted using the dense model's device order.

Flash searches compared GPU expert ranges, partial down projections, CPU
expert ownership, draft cache, microbatch, MTP and CPU/RPC threads. The
current combined context settings are recorded exactly in profiles.json.
More GPU-resident bytes were not always faster: additional partial layers
can add CPU/RPC overhead. Q8 draft cache and a smaller microbatch improved
the combined IQ4_XS baseline without changing model-weight quantization.

## Application headroom

Standalone modes require 896 MiB free GPU memory. Desktop-driven legtop
requires 768 MiB on Desktop and 256 MiB on Legion. Both hosts require 3 GiB
available RAM; combined Flash also budgets prefill workspace at startup.
Desktop's apps remained running. Legion's Apollo was stopped at the user's
request before the search and remains stopped. No other application was killed.

GPU startup checks deduct unresident allocations from raw free memory; the
error now shows both figures and the required reserve. A raw reading above
the reserve does not by itself establish a fit. These checks cannot reserve
memory against another application's later growth.

Available RAM includes reclaimable mmap file cache. A high available-RAM
reading does not mean Flash expert weights are unused or fully resident.
CPU weights and the active lazy Engram lookup compete for RAM and NVMe-backed
pages. Both combined GGUFs have a 28.8 GB IQ4_NL per-layer embedding table;
this search did not change it to BF16.

Minimum RAM below includes startup/workload sampling. GPU values are the
smaller post-task reading from short and occupied checks, not a continuous
minimum or a guarantee under every future application load.

| Target | Model | Context | MTP | Coding mean (range) tok/s | Post-task free VRAM MiB | Minimum sampled available RAM GiB |
| --- | --- | ---: | ---: | ---: | --- | --- |
| desktop | `27b-iq3xs` | 112K | 4 | 74.3 (71.6–76.4) | D 1059 | D 27.30 |
| desktop | `27b-iq3xs` | 84K | 4 | 74.0 (71.7–76.4) | D 2085 | D 27.08 |
| desktop | `27b-iq3xs` | 56K | 4 | 74.2 (71.4–76.2) | D 3106 | D 27.33 |
| desktop | `27b-iq3s` | 96K | 2 | 69.1 (68.6–69.7) | D 1300 | D 27.28 |
| desktop | `27b-iq3s` | 72K | 2 | 69.1 (68.6–69.7) | D 2179 | D 27.11 |
| desktop | `27b-iq3s` | 48K | 2 | 69.1 (68.6–69.6) | D 3054 | D 27.35 |
| desktop | `27b-iq4` | 56K | 2 | 58.7 (58.6–59.0) | D 904 | D 27.30 |
| desktop | `27b-iq4` | 42K | 3 | 67.0 (66.6–67.6) | D 1168 | D 27.14 |
| desktop | `flash-q2` | 256K | 4 | 17.0 (10.9–21.7) | D 961 | D 27.35 |
| desktop | `flash-q2` | 192K | 6 | 21.3 (17.1–24.1) | D 1137 | D 27.43 |
| desktop | `flash-q2` | 128K | 6 | 24.7 (18.6–28.9) | D 1007 | D 27.43 |
| desktop | `flash-iq2` | 50K | 4 | 15.8 (10.5–20.5) | D 1400 | D 27.44 |
| legion | `27b-iq3xxs` | 40K | 2 | 39.5 (39.4–39.6) | L 961 | L 24.71 |
| legion | `27b-iq3xxs` | 30K | 2 | 48.8 (48.4–49.2) | L 983 | L 24.79 |
| legion | `27b-iq3xs` | 32K | 8 | 42.9 (36.9–50.2) | L 983 | L 25.07 |
| legion | `27b-iq3xs` | 24K | 8 | 48.7 (42.9–55.7) | L 951 | L 24.95 |
| legion | `27b-iq3s` | 16K | 8 | 44.1 (38.4–51.3) | L 989 | L 24.89 |
| legion | `27b-iq3s` | 12K | 8 | 46.5 (39.2–54.0) | L 975 | L 24.85 |
| legion | `flash-iq1` | 96K | 3 | 14.8 (11.1–33.9) | L 1057 | L 24.67 |
| legion | `flash-iq1` | 64K | 2 | 14.9 (14.0–16.8) | L 941 | L 24.79 |
| legion | `flash-iq1` | 50K | 3 | 18.6 (15.8–21.0) | L 1103 | L 24.63 |
| legtop | `27b-q6` | 92K | 4 | 49.6 (47.1–52.2) | D 1115, L 941 | D 27.06, L 25.25 |
| legtop | `27b-q6` | 69K | 6 | 54.3 (50.2–59.1) | D 2166, L 529 | D 27.04, L 25.26 |
| legtop | `27b-q6` | 46K | 6 | 54.5 (50.3–59.4) | D 2628, L 1025 | D 27.05, L 25.24 |
| legtop | `flash-iq4` | 192K | 6 | 25.3 (22.0–27.5) | D 3162, L 1581 | D 27.21, L 5.43 |
| legtop | `flash-iq4` | 128K | 6 | 27.8 (25.2–29.7) | D 912, L 1645 | D 27.27, L 4.83 |
| legtop | `flash-iq4` | 64K | 6 | 26.9 (23.1–29.9) | D 972, L 1961 | D 27.22, L 4.00 |

## Functional and occupied-context validation

A passing preset needs two full short coding/Linux/tool conversations and an
append-only occupied conversation using the same effective server command
and settings. Each generated Python/Bash artifact executes in an isolated
validator. The suite checks a structured tool call and actual prefix reuse;
occupied follow-ups require at least 90% prefix reuse. One check-driven
correction is permitted and its time is included. Every code/edit response
must reach 10 tok/s. Probes cannot qualify a preset.

Dense occupied checks use 4K or 8K prefixes. Standalone Flash uses 2K and
combined Flash 8K. Independent LRU-cache implementation requests compare
first and repeated coding workloads. This focused benchmark is not a broad
quality evaluation. A passing short or 8K check is not a full-window speed
or capacity guarantee.

Earlier IQ4_XS near-full 128K/192K measurements used MTP3 and different CPU
placements. Their roughly 16–19 / 15–17 tok/s results remain historical
evidence, not filled-window speeds for the new presets. The earlier 256K
run generated at 10.8–14.5 tok/s but left only about 693 MiB available RAM
on Legion; no replacement filled-256K placement qualified in this search.

XL's best short 64K candidate passed at 10.3–15.8 tok/s, but its 8K occupied
coding response fell to 7.76 tok/s. Other 64K layouts and the tested 128K
layouts failed the speed or memory requirements. Fine CPU-down ownership
and translated layer-boundary trials did not produce a qualifying replacement.
This excludes XL from the current menu, rather than proving all possible
placements are slow. Its files are retained.

Rechecked standalone Legion Flash incumbents also fell below the strict first/short coding floor, despite substantially faster long/warm LRU responses. Failed incumbents are excluded; see the retained presets above for any replacement that qualified.

The all-GPU Q6 stock-memory-clock A/B/A check measured auto-before: 49.0 tok/s, high: 48.5 tok/s, auto-after: 49.2 tok/s. Locking 14,001 MHz did not improve throughput; automatic clocks were restored. No sustained low-clock failure was detected during the search.

## Caching and reproduction

Live KV/recurrent/MTP prefixes are reused, with two recurrent checkpoints for
bounded rewinds. Stopping or switching models discards live KV. Pi history
can be reprocessed; RPC disk weight caching is separate. Persistent disk KV
restoration for incomplete MTP state is not claimed.

Raw reports, exact commands, generated output, failed attempts, RAM/IO/clock
telemetry and review records are under:
`/home/max/app/llm/preset-tuning/overnight-20261107`.
Per-preset settings and qualification summaries are versioned in
[profiles.json](profiles.json). The engine pins remain unchanged: the Flash
Daniel Han revision plus protocol-78 stage patch, and the independent 27B pin.
No new permanent clock lock, power increase or automatic GPU reset was added.

Pi remains local by default, with explicit `--anthropic` selection and private
key entry through `--set-anthropic-key`. No real Anthropic key was supplied
and no paid request was made.

## Final longer-coding review and 48K limit

All 27 selected recipes passed independent LRU-cache implementation checks
with a 4,200-token prompt, including executable validation, both first and
repeated coding responses above 10 tok/s, and live prefix reuse. Legion's
50K Flash option decoded at 16.6 tok/s on the first request and 32.0 on the
repeat; the repeat reused 4,196 input tokens. Its cold prompt took about
127 seconds, versus 0.18 seconds of prompt processing on the repeat.

The additional 49,152-token prefix attempt on legtop IQ4_XS / 192K exceeded
its 12-minute overall case budget during cold prefill, including model load
and warm-up. No decode speed was measured at that occupancy. Available RAM
stayed above 27.2 GiB on Desktop and 5.6 GiB on Legion during the attempt.
The owned server was stopped after the client timeout left prompt processing
active. This is an incomplete larger-occupancy check, not a 48K or full-window
qualification. The selected combined presets retain their completed short
and 8K-prefix evidence.

## Installed Pi verification

Runtime configuration `0d58fcb` was installed and SHA-256 verified on both
hosts (24 program assets each). All 27 presets passed installed CLI checks
on each machine. Component validation passed: 63 LLM, 7 queue, 7 MTP and
27 Pi tests, 104 total.

Each live Pi session created and checked a Python port parser through Bash,
then repeated its checks in a second turn with actual cached-input usage.
Pi's private temporary filesystem is intentional; the tool checks execute
inside that environment.

| Pi client | Backend | Maximum second-turn cached input tokens |
| --- | --- | ---: |
| legion | Legion 27B IQ3_S / 12K | 3,248 |
| desktop | Legion 27B IQ3_S / 12K via tunnel | 3,015 |
| legion | Legion Flash IQ1_S / 50K | 2,913 |
| desktop | Legtop Flash IQ4_XS / 192K | 3,040 |

At completion of the overnight search, IQ4_XS / MTP6 / 192K was running on Desktop, with the Legion
worker and no unnecessary Legion API tunnel. Start a new Pi session after
switching models. No Anthropic request was made.

The longer-coding cold/warm comparison above also includes warmed weight/file
caches; it does not isolate KV caching's contribution to decode speed.

## Explicit restoration of the historical XL setup

At the user's subsequent request, `flash-q4` is restored as the legtop default
at 102,400 tokens (100K), with GPU experts 7,6, CPU down projections
18,29,30 and layer 47's experts on Desktop CPU. It uses MTP3, confidence 0,
F16 draft cache, batch 512, microbatch 256, CUDA graphs and two checkpoints.
This preserves the November 5 inference settings.

Only this model relaxes the memory policy: 256 MiB free VRAM per host,
3 GiB available Desktop RAM and 1 GiB available Legion RAM, without extra
prefill RAM reserve. The historical Legion samples showed 1.4–2 GiB
available RAM and 327–455 MiB free VRAM. The other models retain their
measured policies. This restoration is an explicit exception to the overnight
strict speed/headroom qualification, not a new claim that it passed that
suite. See [the historical 100K test](XL_100K_TRIAL.md) and
[the warm coding repeat](100K_LIGHT_TRIAL.md).

The restored XL profile also explicitly permits Vulkan GPU paging/host-backed
allocations. Its first modern-launcher attempt had 453 MiB raw free Desktop
VRAM and 1,804 MiB unresident GPU allocations, and was rejected by the newer
residency deduction. Only XL now checks its 256 MiB GPU floor against raw free
VRAM, preserving the older host-memory allowance. Other profiles keep the
unresident-allocation deduction.

With the exact old CPU allocation, the restored launch had only 460 MiB
available RAM on Legion today and correctly failed the 1 GiB floor. The
final restoration therefore keeps GPU experts 7,6, all three CPU down
projections and the layer-47 relocation, but executes down projections 29
and 30 on Desktop CPU. This frees 1,200 MiB of Legion RAM while preserving
the 100K/MTP3/cache/batch settings. Historical speeds remain historical
until separately reproduced on this adjusted allocation.

The adjusted XL restoration is running at 100K / MTP3. Its short Python
port-parser request passed executable checks at 10.36 tok/s; an identical
warm coding repeat passed at 15.46 tok/s. A follow-up reused 249 of 268
prompt tokens. Legion had about 1.62 GiB available RAM afterward. These are
short smoke measurements, not a reproduction of the historical filled-100K
coding task. Installed CLI output confirms `legtop: default flash-q4`.

## Profile listing and memory observations

`llm profiles` now prints compact sizes such as `40K`, without duplicate raw
token counts, and a measured speed beside every context choice. Qualified
short coding/edit rates use their harmonic mean. Restored XL retains separate
first/warm smoke labels; missing measurements display `unmeasured`.

[Memory observations for all 28 current presets](MEMORY_PROFILES.md) report
system GPU memory in use and available RAM. The GPU readings include other
apps; available RAM includes reclaimable mapped-weight cache. A clean
model-only physical-RAM figure was not captured consistently, so process RSS
or total-minus-available is not presented as that figure. The XL row is a
later live snapshot of its restored placement.

## Named model/context selection

Each entry from `llm profiles` is now directly selectable with `--model`,
for example `llm start desktop --model 27b-iq3xs-84k`. Each name resolves to
the same context-specific placement, MTP and memory policy as before. Names
without the final `k` are accepted as aliases. Legacy base-model names remain
supported for their default context. The separate `--context` option has been
removed; context selection uses the complete named model preset.
Desktop's default is now `27b-iq3xs-112k` at the user's request. Legion's and
legtop's defaults remain `27b-iq3xxs-40k` and `flash-q4-100k`.
