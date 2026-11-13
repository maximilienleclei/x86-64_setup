# Flash-Next hybrid placement experiment

This experiment keeps Unsloth IQ4_XS, shared Q4_K_M MTP, Q8 main KV, one
conversation slot and 51,200 context. It uses the existing GPUs, CPUs and RAM on
desktop and Legion. It changes placement and drafting; it does not introduce
new model math, approximate routing or new quantization.

## Placement

`--placement hybrid` assigns the trunk's attention and shared paths to GPUs,
while selected routed-expert weights stay in the RAM of the same host. It forces
`--no-op-offload` so those CPU expert operations do not automatically migrate
back to a GPU. It requires `--engine stage --local-rpc-copies` to keep Legion's
CPU/CUDA fallback copies local. The RPC stage extension is documented
[here](../../app/llm/stage_rpc/README.md).

For `--gpu-expert-layers 7,6`, the 48 trunk layers are placed as follows:

| Layers | Attention/shared placement | Routed-expert placement |
|---|---|---|
| 0–17 | Desktop AMD GPU | Desktop RAM/CPU |
| 18–24 | Desktop AMD GPU | Desktop AMD GPU |
| 25–30 | Legion NVIDIA GPU | Legion NVIDIA GPU |
| 31–47 | Legion NVIDIA GPU | Legion RAM/CPU |

The shared output head and MTP module stay on the AMD GPU. These are tensor
placements; the backend scheduler can place individual operations elsewhere.
CPU/GPU expert execution is not concurrent expert-cache execution as in Strata.

The conservative initial layout used 6 and 5 whole expert layers on the GPUs.
The measured 7,6 layout uses more of the available VRAM. Neither layout enables
automatic fitting or silently reduces context.

## Short-prompt measurements

Each case was warmed with the exact workload, then measured with prompt caching
disabled, temperature 0, seed 42 and thinking disabled. The inputs occupied
56–482 tokens, not 50K; outputs were 192 inventory, 192 code, 29 follow-up and
27 tool-call tokens.

| Configuration | Inventory tok/s | Code tok/s | Follow-up tok/s | Tool-call tok/s |
|---|---:|---:|---:|---:|
| Fresh standard layer placement, MTP2 | 10.69 | 14.27 | 13.04 | 16.10 |
| Hybrid 6,5, MTP2 | 11.90 | 14.48 | 10.61 | 15.00 |
| Hybrid 7,6, MTP2 | 12.61 | 15.38 | 12.16 | 13.76 |
| Hybrid 7,6, MTP3 | 13.02 | 18.45 | 12.11 | 17.82 |
| Hybrid 7,6, MTP3, RPC stages | 15.45 | 20.69 | 15.22 | 18.95 |

Code, follow-up and parsed tool-call outputs matched the controls. Inventory
prose varied, as it also did in unchanged-baseline repeats in the earlier
[stage experiment](../../app/llm/stage_rpc/RESULTS.md). No accepted case reported server
errors. These checks do not evaluate general coding quality or prove numerical
equivalence for all prompts.

The stage trace now shows larger eligible groups (including nine-split groups),
unlike the small groups in the original layer-placement experiment. The result
supports combining host-local execution with appropriate placement; it does
not establish that RPC batching alone improves every layout.

## Full-context validation

Matched tests use the existing probe's exact 50,000-token document, temperature
0.6, seed 42, thinking disabled, no prompt reuse, and up to 256 output tokens.
The probe records a message hash so input identity can be checked. Configured
context is not evidence of occupied-context performance; successful full probes
must report at least 50,000 processed prompt tokens.

| Configuration | Input / output tokens | Prompt tok/s | Generation tok/s | Prompt time | Generation time |
|---|---:|---:|---:|---:|---:|
| Fresh standard placement, MTP2 | 50,047 / 256 | 58.44 | 8.82 | 856.44 s | 28.90 s |
| Hybrid 7,6, MTP3, RPC stages | 50,047 / 256 | 96.73 | 12.49 | 517.41 s | 20.41 s |

Both runs processed the identical input (verified by message hash) and 50,303
total tokens without truncation or prompt reuse. Neither reported server
errors. Relative to this fresh control, prompt throughput increased 65.5% and
generation throughput increased 41.6%. Total request time fell from 885.38 to
537.86 seconds, a 39.3% reduction. These are single matched runs with sampled
generation, not a general quality evaluation. The historical 8.17 tok/s result
is not the comparison baseline.

The optimized setup reaches 20 tok/s on the short code case, but remains below
20 tok/s with 50K tokens occupied. Before/after memory snapshots recorded no
OOM events or service swap on either host. Sampled AMD VRAM allocations were
fully resident; these snapshots do not prove uninterrupted residency.

After clearing the long context, the warmed four-case suite passed again.
Code, follow-up and tool-call requests and outputs matched the earlier hybrid
run exactly; inventory prose varied. Generation measured 14.83, 20.62, 14.52
and 19.00 tok/s respectively, with actual RPC stages and no server errors.
This checks reuse of the slot after a long request, including tool-call parsing.
The compact records and runtime configurations are in
[hybrid-results.json](hybrid-results.json).

## Reproduce

Prepare the standard artifacts and the isolated stage runtime as described in
[FLASH_NEXT_TRIAL.md](FLASH_NEXT_TRIAL.md) and [stage_rpc/README.md](../../app/llm/stage_rpc/README.md).
From the repository on desktop:

```sh
python3 app/llm/flash_next_trial.py stop
python3 app/llm/flash_next_trial.py start --engine stage --local-rpc-copies \
  --placement hybrid --gpu-expert-layers 7,6 --draft-tokens 3 \
  --stage-execution --stage-trace
# Wait for the health endpoint to report ready.
python3 app/llm/stage_rpc/benchmark.py --label hybrid --warm-each-case
python3 app/llm/flash_next_probe.py --tokens 50000 --generate 256 --label hybrid-50k
```

For strict output comparison with a recorded control, pass its JSON path with
`--compare` and use `--strict-cases code,followup,tool` only with the recorded
unchanged-baseline evidence of inventory variability. All disagreements remain
in the report.

To restore the original placement and runtime, stop the trial and run
`python3 app/llm/flash_next_trial.py start` without the experimental flags.
The standard `llm` profiles and Pi configuration are separate from this trial.
