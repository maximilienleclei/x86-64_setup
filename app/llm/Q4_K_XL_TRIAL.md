# Flash-Next Q4_K_XL performance trial

The later [combined tuning comparison](TUNING_2026_11_05.md) includes compression,
AMD high policy, CUDA graphs and live checkpoints. Its fresh 50K results still
favor IQ4_XS: prose 15.98 versus 9.88 tok/s, coding 20.99 versus 16.60 tok/s.
The initial measurements below are retained as the earlier control.

This comparison keeps the model revision, shared Q4_K_M MTP module, MTP3,
Q8 main KV, 51,200 context, one slot and the stage runtime fixed. It compares
UD-Q4_K_XL against the tuned [IQ4_XS placement](HYBRID_PLACEMENT.md), rather than
against the older stock layer placement. Prompt reuse is disabled in benchmarks.

## Why test a larger quant?

The quant label does not describe every tensor. At the pinned revision, IQ4_XS
uses IQ3_XXS for many expert gate/up tensors, with other expert tensors varying
by layer. Q4_K_XL uses Q4_K for those gate/up tensors in most layers. For example,
layer 0 changes from IQ3_XXS gate/up and Q5_0 down to Q4_K gate/up and Q5_1 down.
Different CPU/GPU kernels can outweigh the difference in bytes, so file size
alone does not predict generation speed.

The lookup shard is byte-identical in both quants: 28,800,138,432 bytes. Q4_K_XL
main computational tensors total about 82.52 GB, versus 64.86 GB for IQ4_XS.
That is a substantial increase in the working weights, not just SSD capacity.
The exact tensor sizes and types were read from the GGUF headers.
The later [residency trial](XL_RESIDENCY_TRIAL.md) directly sampled local CPU
tensor pages: tested rebalancing and higher RAM caps did not keep all working
weights resident. Combined nominal memory capacity is not proof of residency.

## Reproduce

Fetch the pinned model without rebuilding the existing runtime:

```sh
python3 app/llm/flash_next_trial.py fetch --quant Q4_K_XL
```

Fetch verifies file sizes and SHA256 digests. Identical verified shards can be
hard-linked from the existing quant. Downloads and receipts remain outside Git.
`prepare --quant Q4_K_XL` additionally builds the standard isolated runtimes;
it requires the trial to be stopped, just as the original prepare command did.

The helper supports partial expert placement through
`--cpu-expert-down-layers`: gate/up tensors remain on the GPU while the selected
down tensors run on that host's CPU. This changes placement, not model math.
The Q4_K_XL trial services have a 28 GiB RAM limit per host and no service swap,
to contain a failed memory experiment. File-backed weights can still be paged
from NVMe within that budget; a successful load alone is not proof of good speed.

The benchmark's `--compare-quants --compare CONTROL.json` records output
changes without requiring exact output equality between different weights.
Inventory, code and tool inputs must match apart from the model alias. The
follow-up includes each model's generated code, so its input may differ and
its speed is not a comparison on identical input. Parsed required tool calls
and server errors are checked independently for every quant.

## Initial measurements

The Q4 placement uses six GPU expert layers per host, with layer 30's down
tensor on Legion's CPU. IQ4 uses the validated 7,6 whole-layer placement.
Both use MTP3 and RPC stages. The initial runtime is the recorded protocol-77
build; subsequent runtime experiments must be reported separately.

| Short workload | Fresh IQ4_XS generation tok/s | Q4_K_XL generation tok/s |
|---|---:|---:|
| Inventory | 14.35 | 13.46 |
| Code | 20.59 | 17.18 |
| Follow-up | 15.05 | 14.09 |
| Tool call | 18.55 | 16.48 |

Inventory and code inputs are identical apart from the model alias, with 192
output tokens each. Code text differs across quants. The follow-up incorporates
that different code and is therefore not a comparison on identical input.
Required tool-call parsing passed, actual RPC stages executed and no server
errors were reported. This suite is not a general quality evaluation.

| Occupied 50K workload | IQ4_XS | Q4_K_XL |
|---|---:|---:|
| Input / output tokens | 50,047 / 256 | 50,047 / 256 |
| Prompt tok/s | 96.73 | 84.99 |
| Generation tok/s | 12.49 | 8.30 |
| Prompt time | 517.41 s | 588.87 s |
| Generation time | 20.41 s | 30.72 s |

The full-context message hash matches the previous IQ4 control. Both processed
50,303 total tokens with no prompt reuse and no server errors. These are single
sampled runs; output text differs. Q4 generation is about 33.6% slower here.

Desktop read 77.6 GB from NVMe across the initial Q4 warmed short suite,
including warm-ups. Before/after snapshots recorded no service OOM events,
swap or RAM-cap hits on either host. Allocated AMD VRAM was fully resident in
those samples. The substantial file paging is consistent with the larger CPU
weight working set exceeding desktop's available RAM; the configured 28 GiB
service cap was not reached. Increasing the cap alone would not address that.
The raw source reports and compact records are in
[q4-k-xl-results.json](q4-k-xl-results.json).

After clearing the long context, the same Q4 code, follow-up and parsed tool
outputs matched the initial Q4 run exactly, with no server errors. Code
generation repeated at 18.03 tok/s. Inventory measured 13.25 tok/s; this repeat
still did not beat the fresh IQ4 control. Per-case process I/O and page-fault
counters are included in the repeat report.

To reproduce this initial Q4 placement:

```sh
python3 app/llm/flash_next_trial.py stop
python3 app/llm/flash_next_trial.py start --quant Q4_K_XL --engine stage \
  --local-rpc-copies --placement hybrid --gpu-expert-layers 6,6 \
  --cpu-expert-down-layers 30 --draft-tokens 3 --stage-execution --stage-trace
```
