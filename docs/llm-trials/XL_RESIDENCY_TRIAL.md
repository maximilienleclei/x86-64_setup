# Q4_K_XL residency trial — 2026-11-05

The tested placements did not keep all computational weights resident. Adding
GPU expert tensors and raising the local RAM cap did not establish full
residency. The previous claim that the computational tensors fit was a nominal
capacity calculation, not an observed property of the running model.

## What was measured

The pinned Q4_K_XL computational tensors total 82.52 GB (76.86 GiB), excluding
the separate 28.80 GB lazy lookup tensor. The existing 6,6 placement assigns
29.14 GiB of expert and token-embedding tensors to desktop CPU RAM. Legion's
expert CPU tensors account for another 26.22 GiB. Model weights alone exclude
MTP, context/state, compute buffers, host-visible GPU allocations and the OS.

[The residency probe](../../app/llm/flash_next_residency.py) reads the live server's hybrid
placement rules and GGUF tensor offsets. Linux `mincore` samples cache-resident
pages for the exact local CPU tensors and the lazy lookup tensor separately.
It does not read weight data during an ordinary sample. `--touch-cpu` reads one
byte per local CPU tensor page before sampling, without prefetching the lookup
table. Page reads are not memory locking. The sample scans multiple tensors;
it is not an atomic or continuous residency guarantee. Pages touched by the
probe can be charged to its own cgroup rather than the server's cgroup.

Source-file residency cannot establish residency of GPU or remote copies.
However, missing local CPU pages suffice to disprove full weight residency.
The before/after memory snapshots also record process I/O, service memory
pressure, AMD VRAM/GTT domains and NVIDIA usage. Storage counters include intended
lazy lookup reads; they do not attribute all I/O to computational weights.

All XL cases use the same quant/model revision, MTP3, Q8 main KV, 51,200
allocated context, one slot, lossless protocol-78 stages, AMD high, CUDA graphs
and two live checkpoints. The performance inputs occupy 56–482 tokens, with
192 inventory/code output tokens and shorter follow-up/tool outputs. Each
exact workload is warmed before measurement; prompt reuse is disabled.
These are short workloads, not a repeated occupied-50K benchmark.

## Placements and pressure

The control uses `--gpu-expert-layers 6,6 --cpu-expert-down-layers 30`.
The GPU-shifted candidate uses `--gpu-expert-layers 7,6
--cpu-expert-down-layers 18,30`: layer 18 gate/up move to AMD while its down
tensor stays on desktop CPU. This moves 900 MiB of assigned weights from CPU
to GPU and reduces local CPU tensors to 28.27 GiB.

The default service RAM cap is 28 GiB per host. Further candidate tests wrote
29 and 29.5 GiB directly to the live desktop cgroup's `memory.max`; the actual
kernel value is recorded separately from systemd's configured `MemoryMax`.
Stopping the trial destroys this temporary override. These were bounded
runtime experiments, not persistent changes to startup or to Legion's cap.

The control reached only 82.0% local CPU tensor residency after warm-up and
85.5% after explicitly reading all local CPU weight pages. The GPU-shifted
candidate reached 82.3% after warm-up and 82.7% after explicit page reads.
The control's peak service memory was 26.08 GiB, below its 28 GiB cap, with no
cap hits. Raising a cap cannot create additional physical RAM. Variation
between page-cache samples and request ordering prevents attributing small
residency changes to the cap alone.

The GPU-shifted after-run sample also had 1,062 MiB of process GTT residency,
versus 327 MiB in the control; process VRAM residency increased only 126 MiB.
These domains do not identify individual tensors, but the assignment change
clearly did not translate into 900 MiB of additional observed VRAM residency.

## Results

| Placement / local RAM cap | CPU resident after warm-up | CPU resident after explicit reads | Inventory tok/s | Code tok/s | Follow-up tok/s | Tool tok/s |
|---|---:|---:|---:|---:|---:|---:|
| Control / 28 GiB | 82.0% | 85.5% | 16.35 | 22.35 | 19.11 | 20.62 |
| More AMD / 28 GiB | 82.3% | 82.7% | 15.69 | 24.54 | 19.33 | 22.86 |
| More AMD / 29 GiB | 85.0% | 64.6% | 13.83 | 23.97 | 19.40 | 20.79 |
| More AMD / 29.5 GiB | 83.8% | 87.1% | 15.85 | 24.20 | 18.06 | 18.65 |

In the first two runs explicit reads followed the benchmark; in the cap runs
they preceded it. This ordering and shared system file-cache state matter:
the percentages are observations, not a controlled monotonic cap response.
The higher-cap process peaked at 26.47 GiB, with zero cap hits, OOM events or
service swap. The best explicit-read sample still lacked 3.64 GiB of local
CPU weight pages. After benchmark warm-up, missing pages ranged from 4.23 to
5.24 GiB across the four configurations. No tested placement established full
RAM/VRAM residency.

The GPU move improved short-code generation 9.8% in the first comparison but
slowed inventory prose. Repeating with higher caps did not show a balanced
improvement. Generated inventory/code content differed from the control;
follow-up inputs therefore also differed. Required tool calls were valid and
all four suites had no reported server errors, but these are not accepted
strict-output-equivalent optimizations or a general quality evaluation. Code
answers are limited to 192 tokens here; their speed is not the complete-code
occupied-50K result in the main tuning report.

## Restored profile and positive control

The selected IQ4_XS 7,6 profile was restored with MTP3, 51,200 context,
compression, AMD high, CUDA graphs and two checkpoints. After explicit local
CPU prefetch it showed 99.986% CPU tensor residency; after a generated `READY`
smoke reply it showed 99.993%. These are local CPU page snapshots, not a claim
that every IQ4 computational tensor stays continuously resident. The live
lookup table remains separately SSD-backed.

The health check passed and the actual server `memory.max` returned to `max`,
confirming that the temporary XL cap experiment did not persist. Normal `llm`
and Pi profiles were unchanged. The candidate is retained as an experiment,
not selected as a replacement for the balanced IQ4 profile.

## Reproduce the residency check

With either recorded hybrid profile running:

```sh
python3 app/llm/flash_next_residency.py --label xl-warmed
python3 app/llm/flash_next_residency.py --label xl-prefetched --touch-cpu
```

Full per-tensor reports and raw benchmark output remain under
`/home/max/app/llm/flash-next`. The compact [results](xl-residency-results.json)
record placement commands, runtime fingerprints, cache samples, request
comparisons, storage reads, timing and memory-pressure counters.
