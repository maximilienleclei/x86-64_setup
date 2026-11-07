# Local inference rollout — November 6–7, 2026

IQ4_XS is the combined default; Q4_K_XL did not qualify under the speed/headroom requirements. Retained presets require at least 10 measured coding tok/s,
working code/shell/tool/cache checks, and 1 GiB VRAM plus 3 GiB available
RAM on every participating machine. Models remain on disk when an option is retired.

| Target | Model option | Context presets | MTP | Measured coding tok/s |
| --- | --- | --- | --- | --- |
| desktop | `27b-iq3xs` | 112K, 84K, 56K | 2 | 37.1–69.9 |
| desktop | `27b-iq3s` | 96K, 72K, 48K | 2 | 33.1–69.7 |
| desktop | `27b-iq4` (default) | 56K, 42K | 2 | 26.1–34.4 |
| desktop | `flash-q2` | 256K, 128K | 3 | 11.0–21.3 |
| desktop | `flash-iq2` | 50K | 3 | 11.0–18.4 |
| legion | `27b-iq3xxs` (default) | 40K, 30K | 2 | 34.1–43.3 |
| legion | `27b-iq3xs` | 32K, 24K | 2 | 31.1–40.0 |
| legion | `27b-iq3s` | 16K, 12K | 2 | 33.3–35.9 |
| legion | `flash-iq1` | 128K, 64K | 3 | 10.5–18.2 |
| legtop | `27b-q6` | 92K, 69K, 46K | 2,3 | 31.8–42.4 |
| legtop | `flash-iq4` (default) | 192K, 128K, 64K | 6 | 21.6–27.6 |

The manifest records exact per-context placement, CPU FFN layers, MTP depth,
confidence threshold, batch sizes, memory observations and report labels.
Tests use deterministic coding/Linux requests with thinking disabled. Each
confirmation runs two task repetitions; a failed artifact gets at most one
check-driven correction, with its time and original failure retained. Versions 3–4
allow complete range-edit responses and tool-call JSON instead of truncating
them at the earlier 500/96-token caps; context calibration is constrained to
READY while retaining the same tool schema. This is a focused functional benchmark,
not a general quality evaluation or a runtime throughput guarantee. Some
2K repository-prefix cases repeatedly sorted full paths instead of the requested
basenames; those failed attempts remain recorded. Short-conversation passes
do not establish correctness for every longer conversation.

## Context occupancy and limits

The table measures representative conversations (0, 2K or 8K initial tokens)
with the full configured context allocated. Higher occupancy can lower decode
speed and greatly increase cold prefill time. Final placement/depth settings
have not all been rechecked at a filled window.

Earlier IQ4_XS placements passed near-full 128K and 192K conversations at
approximately 16–19 and 15–17 coding tok/s respectively. Those used MTP3
and different CPU placement; their measurements are preserved separately in
the manifest, and are not presented as full-window speeds of the new MTP6 presets.

The 256K IQ4_XS run processed 258,345 input tokens and generated correct
code at 10.8–14.5 tok/s, but Legion available RAM fell to about 693 MiB.
That fails the requested 3 GiB reserve. Rebalanced allocations recovered
startup headroom, but were not qualified at a filled window; 256K is retired.
Q4_K_XL larger contexts also fell below the practical speed/headroom requirements.
The final 64K XL trial moved another expert layer to Desktop CPU to preserve
Legion RAM. Its first coding generation reached only **6.75 tok/s**, so the run stopped
and XL was excluded under the requested floor.

Standalone Desktop Q2_0 reached the native 256K allocation. The tested 192K
settings either fell below the floor or failed structured tool checks, so only
the passing 256K/128K sizes remain; the requested 75% option is excluded. IQ2_XS is its
largest passing tested quant at 50K; the larger Q2_K_XL trial fell to 6.85
coding tok/s. Legion's Q2_0, IQ2_XS, Q2_K_XL and IQ1_M candidates did not
sustain the floor. IQ1_S passed at 128K and 64K; tested 96K placements fell
below 10 tok/s and are excluded rather than offered as an unverified 75% preset.
These are measured choices under current application load, not mathematical
limits on what can be memory-mapped.

The 28.8 GB per-layer token-embedding table is an **active lazy lookup**,
not unused data. Selected rows and CPU expert weights compete for reclaimable
file cache. RAM+VRAM residency is not guaranteed; NVMe reads and app activity
can change the speed materially.

## Placement, MTP and GPU health

Lower-window Flash placements use more GPU experts where the reserve permits.
Moving selected down projections or complete expert layers to Desktop CPU
balances Legion's smaller VRAM/RAM budget. The 27B tuner keeps attention on
GPU and finds the smallest CPU FFN placement meeting a margin above the reserve.
In legtop 27B mode those CPU FFNs execute on Desktop; the per-GPU tuning
counts describe which GPU allocation they were removed from. Flash-Next
can additionally place experts on Legion CPU through the stage RPC backend.
MTP comparisons use task completion time and functional checks, rather than
acceptance rate alone. A faster draft setting is rejected if it fails those checks.

The post-recovery CUDA probe reached 2,565 MHz SM / 14,001 MHz memory,
100% utilization and 54–58°C. The persistent 232 MHz lock was not reproduced.
Temporary stock clock floors improved a warmed complete legtop task sequence
by only about 1.5%; clocks and the balanced laptop profile were restored.
Cold-versus-warm file-cache effects were substantial. The authorized AC
keep-awake policy remains; no permanent clock lock, power increase, app kill
or automatic GPU reset was added. See [clock investigation](LEGION_CLOCK_INVESTIGATION.md)
and [PMU investigation](LEGION_PMU_INVESTIGATION.md).

The depth comparison covers the standalone default 27B models at their
largest preset and combined Q6 at 92K. Other 27B contexts retain MTP2.
These are the best passing settings in the bounded tests, not an exhaustive
search of every depth/placement combination.

Mean model-request seconds per short coding/edit/shell/tool sequence; lower is better.

| Target | MTP1 | MTP2 | MTP3 |
| --- | ---: | ---: | ---: |
| Desktop 27B IQ4 at 56K | 46.21 | 39.98 | 45.03 |
| Legion 27B IQ3_XXS at 40K | 26.56 | 22.23 | 23.94 |
| Legtop 27B Q6 at 92K | 39.86 | 33.00 | 30.74 |

## Pi and caching

```sh
llm start legtop
pi                              # local by default
pi --local
pi --set-anthropic-key           # hidden prompt, once per host
pi --anthropic
pi --anthropic --model opus
pi --providers
```

The key is stored privately, outside model config and command arguments.
Provider selection is explicit, with no automatic cloud fallback. No real
Anthropic key was supplied and no paid request was made. Provider tests use
isolated mocks for both installed SDK versions.

Local requests reuse live KV/recurrent/MTP prefixes; tool follow-ups check
actual cached-token usage. Two recurrent checkpoints support bounded rewinds;
the global slot RAM pool stays disabled. Stopping or switching models loses
live KV. Pi session history survives and can be reprocessed; disk weight
caching is separate from conversation caching. Persistent disk KV restoration
for incomplete MTP state is not claimed.

Pi adapts output and compaction budgets to the selected local context,
including the small 12K/16K options. It recreates its missing gateway unit on
launch. Installed coding/tool/cache checks passed on both SDK versions, including
the small 12K preset and the final combined Flash default.

## Reproduction

Exact reports, commands, timings, outputs, telemetry and failed attempts:
`/home/max/app/llm/preset-tuning`. Final per-preset summaries are versioned in
[profiles.json](profiles.json). Deployment receipts verify installed assets
on both hosts against their Git revision. Installed Pi session artifacts live
under `preset-tuning/pi-validation` on the machine running the test.

## Installed verification

Revision `d9cd8e7` installed and SHA-256 verified 24 program assets per host.
All 25 configured presets passed installed CLI checks on each host.
Automated validation passed: 58 LLM, 7 queue, 7 MTP and 27 Pi tests (99 total).

Each real Pi session wrote and checked a Python function through tools, then
reran its checks in a second turn with actual cached input usage:

| Pi client / SDK | Backend | Second-turn cached input tokens (maximum) |
| --- | --- | ---: |
| legion / 1.0.2 | Legion 27B IQ3_S / 12K | 4,342 |
| desktop / 0.87.1 | Legion 27B IQ3_S / 12K via SSH | 3,112 |
| desktop / 0.87.1 | Legtop Flash IQ4_XS / 192K | 2,964 |

The final IQ4_XS / MTP6 / 192K service is running on Desktop with a Legion
worker and a verified Legion API tunnel. Both local API endpoints are ready.
No Anthropic key was supplied and no paid request was made.

## Revised Legion VRAM preference

For Desktop-driven legtop use, the requested Legion GPU margin is now
256 MiB. Desktop keeps its 1 GiB GPU margin; both hosts retain 3 GiB
available RAM. Standalone modes retain the original 1 GiB GPU margin.
Existing measurements above record the earlier policy, and this change
alone does not alter their placements. The immediate XL recheck found
Desktop headroom was also tight: 339 MiB with the historical 100K placement,
30 MiB with the 6/6 balanced 100K candidate, and 131 MiB at 64K. These were
startup rejections, not generation speed measurements.

A subsequent ten-hour placement search uses an 896 MiB Desktop/standalone
VRAM floor, 256 MiB on Legion during legtop, and the same 3 GiB RAM reserve.

The combined search subsequently permits 768 MiB free Desktop VRAM, while
standalone modes remain at 896 MiB and Legion keeps its 256 MiB combined
minimum. The smallest XL down projection is approximately 600 MiB, so GPU placement
changes have coarse memory steps. This permits testing layouts slightly below
the original margin, within the requested tolerance. The launcher also deducts
unresident GPU allocations from raw free VRAM; a raw reading above the minimum
alone does not establish a fit. Final retained layouts still require
post-workload headroom and functional validation.
