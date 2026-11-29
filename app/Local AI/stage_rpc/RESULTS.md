# First RPC stage milestone — 2026-11-05

The initial prototype worked on desktop's Vulkan GPU and Legion's CUDA GPU/CPU,
but these tests **did not establish a useful end-to-end speedup**. The standard
trial was restored after this initial testing; the prototype remains opt-in.

These results apply to the original layer placement. The later
[hybrid placement experiment](../../../docs/llm-trials/HYBRID_PLACEMENT.md) tests larger host-local
groups after moving attention/shared paths onto GPUs; its results are separate.

Both the normal and prototype trials used Unsloth IQ4_XS, shared Q4_K_M MTP,
two draft tokens, the existing layer split, Q8 main KV and 51,200 context.
These workloads occupied only 56–482 prompt tokens, not 50K. None of the numbers
below should be compared directly with the earlier 8.17 tok/s at 50K occupied
context. The inventory generated 192 tokens; code 192; follow-up 29; tool call 27.

## Correctness and actual execution

- The tensor check alternated twelve additions across the real remote CUDA and
  CPU backends, with four sets of changed inputs and reused graphs/buffers.
  With ordinary and local-copy workers, all sixteen evaluations matched all
  1,024 expected float values exactly. The check asserted that stages actually
  executed when enabled, and rejected unsupported preflight candidates.
- Code, the follow-up and parsed tool arguments matched across the original,
  patched ordinary, bundled and local-copy variants. Required tool calls returned
  `lookup_symbol` with `{"name":"parse_settings"}`. No tool was executed.
- Greedy inventory prose differed even between unchanged baseline repeats. The
  benchmark keeps that disagreement visible; it does not count it as exact
  equivalence. Stable cases were checked with `--strict-cases code,followup,tool`.
  These checks are not a numerical equivalence proof for arbitrary model output.
- Accepted model runs reported no server errors. An early run with zero eligible
  stages was excluded; the benchmark now rejects that silent-fallback case.

## Performance

The last comparison warmed each exact workload before its measured request,
with prompt caching disabled for both warm-up and measurement:

| Workload | Standard tok/s | Local copies only tok/s |
|---|---:|---:|
| Inventory | 11.56 | 10.47 |
| Python code | 12.53 | 14.60 |
| Follow-up | 13.52 | 13.56 |
| Tool call | 16.48 | 13.53 |

Across 440 generated tokens, summed server generation time was **35.410 s
standard versus 35.319 s local-copy**. Total measured request time, including
uncached prompt processing, was 52.069 s versus 51.254 s. The mixed per-case
results, baseline variation and nonidentical inventory prose do not establish
a repeatable throughput advantage. In particular, 20 tok/s has not been reached.

The separate bundled run generated code at 14.17 tok/s, with 67 real stage calls;
the initial standard code case reached 14.62 tok/s. Initial patched ordinary
code cases ranged from 12.18 to 12.82 tok/s before per-case warm-up. These are
diagnostic observations, not evidence of a general speedup.

## What the prototype established

The original worker's direct buffer-copy path can return false for CPU/CUDA
copies. The coordinator then downloads and re-uploads tensors although their
source and destination are both on Legion. The opt-in local-copy path handles
that fallback on Legion using the existing generic tensor-copy implementation.

For the stable code case, initial ordinary runs received about 70.5 MiB and
sent 281.8–282.0 MiB over the direct interface. Local copies received about
49.9 MiB and sent 262.2 MiB: roughly **29% less received traffic, 7% less sent,
and 11% less combined traffic**. Whole-interface counters include unrelated
traffic. Bundling gave approximately the same traffic reduction, so its main
observed benefit was the same local copy, not a separate bandwidth gain.

The existing model graph fragmented into many backend splits; eligible groups
in the bundled model test contained only two splits. A representative group
sent about 770 KB, including 315 KB of input snapshots, and executed in roughly
18–20 ms on Legion. Small groups cannot remove most coordinator involvement.
The next substantial experiment should change where a host's work is scheduled,
including GPU attention and local CPU/GPU expert cooperation, rather than simply
batching more of the same RPC messages. Prepared graph caching remains an option
if its measured serialization cost justifies it.

## Evidence

The compact [results.json](results.json) records timings, Ethernet counters,
stage counts and output hashes, including unchanged-baseline controls. It also
identifies the pinned model/base and final source patch. Historical rows include
incremental prototype builds. Full requests, outputs, logs, build receipts and
raw reports remain in `/home/max/app/Local AI/flash-next` outside Git.

The [README](README.md) gives build, tensor-check, comparison and restore commands.
The patch applies to a clean pinned source worktree. The recorded source matches
the built experiment; CUDA kernels were reused from the original matching trial,
while the core, RPC and CPU components were rebuilt.
