# Q4_K_XL at 100K context — 2026-11-05

**Q4_K_XL passed the actual 100K test: 13.79 coding tok/s and 8.93 prose
tok/s, with a cached follow-up in 2.73 seconds.** It is usable but did not meet
the 20 tok/s target on these workloads.

This experiment retains Q4_K_XL, shared Q4_K_M MTP3, Q8 main KV, one slot,
lossless protocol-78 stages, AMD high, CUDA graphs and two live checkpoints.
It allocates 102,400 context and exercises a fresh 100,047-token prompt,
followed by a complete coding answer over the retained document and a cached
follow-up. Configured capacity alone is not the success criterion.

## Results

| Request | Input tokens | Cached input tokens | Output tokens | Generation tok/s |
|---|---:|---:|---:|---:|
| Fresh XL prose over 100K document | 100,047 | 0 | 256 | 8.93 |
| XL coding question over retained document | 100,104 | 99,787 | 449 | 13.79 |
| Earlier IQ4 fresh prose, same document | 100,047 | 0 | 256 | 13.29 |
| Earlier IQ4 coding question | 100,104 | 99,787 | 608 | 19.96 |

The fresh XL prompt processed at 85.92 prompt tok/s: 1,164.40 seconds
(19.41 minutes), followed by 28.54 seconds of generation. The complete request
took 1,193.04 seconds. The coding request processed 317 new tokens in 13.28
seconds, then generated the complete Python answer in 32.48 seconds. MTP
accepted 335 of 342 drafted coding tokens; drafting was active, not bypassed.

The subsequent follow-up reused 100,553 of 100,572 input tokens and returned
`CACHE_OK` in 2.73 seconds. This establishes live prefix reuse, not persistence
across process restarts. All three requests reported no server errors.

The coding answer was reviewed before execution. All four generated unit tests
and independent missing-key, hit ordering, update and eviction checks passed.
This single example does not establish general quant quality. Generated
responses differ between quants; these are workload measurements, not
identical-output performance comparisons or guaranteed throughput.

XL coding was 30.9% slower than the earlier IQ4 100K coding example, and prose
was 32.8% slower. Against the earlier XL 50K placement, coding was 16.9% slower
and prose 9.6% slower. Placement also changed, so those differences do not
isolate the effect of increasing context length.

A later [light-occupancy test](100K_LIGHT_TRIAL.md) keeps this 102,400 allocation
and placement while using about 4K input tokens. It separately records warmed
prose, the first complete coding request and an exact-request coding repeat.

## Placement

The first attempt used GPU experts 7,6 with down tensors 18,29,30 on their
owning CPUs. Moving layer 29's down tensor to Legion CPU frees 600 MiB of
NVIDIA space for the larger cache. However, Legion's worker was killed by the
kernel OOM killer during model loading, before inference. Its journal reported
a 27.5 GiB peak with a 28 GiB service cap. That failed attempt has no throughput
result and is retained in the records.

The retry additionally moves layer 47's routed experts from Legion CPU to
desktop CPU, freeing 1,750 MiB on Legion. Its attention and shared paths still
run on the assigned GPU. The new `--local-expert-layers` option inserts explicit
local CPU overrides before the generic remote rules, because the engine uses
the first matching tensor pattern. It only accepts layers otherwise assigned
to remote CPU under hybrid placement.

The retry loaded at 102,400 context. The before-request snapshot showed
455 MiB NVIDIA free, 25.89 GiB current / 27.25 GiB peak service RAM on Legion,
and no retry OOM events. Desktop's file-backed expert pages remain reclaimable;
this is not a fully resident configuration. AMD memory domains alone cannot
identify which individual tensors reside in GTT versus VRAM.

## Memory and storage

The retry completed without service swap, OOM events or RAM-cap hits on either
host. Peak service RAM was 26.48 GiB on desktop and 27.25 GiB on Legion.
The final NVIDIA sample left 325 MiB free. The sampling showed only 77.5% of
desktop's local CPU tensor pages cached, with about 6.74 GiB uncached. The
32.19 GB local CPU weight assignment includes the relocated layer 47.

Desktop's process storage-read counter increased by 107.73 GB during the fresh
request and by another 9.80 GB between that measurement and completion of the
coding request. The second interval also includes lightweight memory/residency
sampling. These counts include lookup reads and computational weight paging;
they do not directly measure time spent waiting for storage.

The selected IQ4_XS/MTP3 51,200-context profile was restored after the experiment
and verified with health, model/context checks and a generated `READY` reply.
No standard `llm` or Pi profile was changed. Compact [records](xl-100k-results.json)
retain the failed first attempt, completed requests, I/O counters, memory and
residency snapshots, generated-code checks and restoration verification.

## Reproduce

With the pinned model files and stage builds already prepared:

```sh
python3 app/llm/flash_next_trial.py stop
python3 app/llm/flash_next_trial.py start --quant Q4_K_XL --engine stage \
  --local-rpc-copies --placement hybrid --gpu-expert-layers 7,6 \
  --cpu-expert-down-layers 18,29,30 --local-expert-layers 47 \
  --draft-tokens 3 --stage-execution --stage-trace --stage-compress \
  --amd-high --cuda-graphs --ctx-checkpoints 2 --context 102400
python3 app/llm/flash_next_probe.py --tokens 100000 --generate 256 --label xl-100k
# Use the full report path printed by that command:
python3 app/llm/flash_next_code_probe.py --from-full-report /absolute/full-report.json --label xl-100k-code
```

The API is `http://127.0.0.1:8081/v1`, alias `flash-next-q4-k-xl`.
Generated code is saved for review; the coding probe does not execute it.
The earlier [50K comparison](TUNING_2026_11_05.md) uses a different XL placement,
so comparing its throughput does not isolate context length from placement.
The same-document IQ4 100K run is a separate quant/configuration comparison.

Raw requests, responses, logs and failed-attempt evidence remain under
`/home/max/app/llm/flash-next`.
