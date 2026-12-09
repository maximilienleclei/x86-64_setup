# RPC host-stage prototype

> Record. The patch and its build are in `app/Local AI/stage_rpc/`; the check and
> benchmark scripts named below were removed on 2026-11-29 (git history has them).

This is the first step toward a distributed inference runtime for desktop and
Legion. It extends the pinned Flash-Next trial engine; it does not implement new
model kernels or replace the standard `llm` profiles.

The [first measured results](STAGE_RPC_RESULTS.md) show reduced Ethernet traffic and passing
integration checks, but no meaningful overall speedup. The prototype stays opt-in.
The subsequent [hybrid placement](HYBRID_PLACEMENT.md) improved performance.
The [lossless transport experiment](STAGE_RPC_LOSSLESS_TRANSPORT.md) adds optional packet
compression and Vulkan upload-staging reclamation to that setup.

The normal scheduler builds and allocates the graphs. With stage execution on,
it finds consecutive splits belonging to the same RPC host and sends their
input copies and graphs in one ordered request. Legion executes them locally,
including CUDA-to-CPU copies that ordinary RPC can otherwise bounce through the
coordinator. One response reports completion and execution timings.

The independent `--local-rpc-copies` experiment makes ordinary RPC's CPU/CUDA
copy fallback execute entirely on Legion too. It can run with stage bundling
off, separating the effect of fixing local copies from batching graphs.

This milestone batches existing operations. The worker does not yet construct a
whole layer block autonomously, cache prepared stage plans, or overlap CPU/GPU
expert execution. Those are later changes whose value depends on measurement.

## Constraints

- Same model math, tensor placement and MTP driver as the standard trial.
- No model-specific code in the stage protocol or scheduler hook.
- Versioned private extension, experimental RPC protocol **78**, separate build
  directories. It cannot connect to ordinary RPC protocol 7 by accident.
- Preflight has no side effects. Unsupported boundaries use ordinary RPC;
  execution errors fail the request instead of replaying mutated state.
- At most 64 splits per stage, 16 MiB of host inputs, 256 MiB per packet and
  4,096 records. Large weight copies are excluded to avoid converting sparse
  expert offload into whole-weight transfers.
- Host inputs are snapshotted after synchronizing prior work and applied at the
  original positions in the sequence, preserving allocator reuse and ordering.
- Evaluation callbacks disable stage bundling. Pipeline overlap is not a goal
  of this synchronous first version.
- Model state, KV allocations and MTP rollback remain managed by the original
  llama.cpp context. Stages execute the same operations in the same order.

## Build

First prepare the standard trial as described in [FLASH_NEXT_TRIAL.md](FLASH_NEXT_TRIAL.md).
Then, from the repository on desktop:

```sh
python3 "app/Local AI/stage_rpc/build.py" --reuse-cuda
```

This creates a separate worktree at
`/home/max/app/Local AI/flash-next/stage-source`, applies the recorded patch, builds
the Vulkan server, transfers that source to Legion and builds its RPC worker.
`--reuse-cuda` links the existing trial's CUDA kernels after checking the original
source/ABI headers; it rebuilds the core, RPC and CPU components. It changes no
existing backend ABI. Omit that flag to rebuild CUDA from source as well.
The build writes a patch/build receipt to `stage-build.json` beside the trial.
Protocol 78 requires LZ4 headers and the LZ4 library on both hosts. The function
API remains stage v1; the private wire version changed for compressed requests.

The patch is based on
`danielhanchen/llama.cpp@6fcaa16f4b360649933a54d1f91ad40ed35c0e11`.
It is recorded here so this experiment is reproducible, rather than relying on
uncommitted edits in an installed runtime. The original engine is preserved.

## Tensor integration check

On desktop:

```sh
python3 "app/Local AI/stage_rpc/check.py"
python3 "app/Local AI/stage_rpc/check.py" --local-rpc-copies
python3 "app/Local AI/stage_rpc/check.py" --local-rpc-copies --compress
python3 "app/Local AI/stage_rpc/check.py" --local-rpc-copies --compress --cuda-graphs
```

The check alternates twelve additions between the actual remote CUDA and CPU
backends. Four sets of changed host inputs must match exactly with stages both
off and on, including reused graphs and allocation buffers. It also checks
preflight rejection of single-step and mixed local/remote candidates and asserts
that stage execution actually occurred. The runner starts a temporary worker
on port 50054, waits for readiness and stops it afterward, including on failure.
The current check uses 16,384 floats per input and requires an actually compressed
stage when `--compress` is selected. The build also produces `stage-codec-smoke`
and `vulkan-staging-smoke`; their purposes and invocation are documented in the
lossless transport experiment.

## Model comparison

The prototype uses the same dedicated trial services, model, endpoint and logs.
Stop the previous trial before changing modes. The default launch is still the
standard engine; stage execution requires explicit flags.

```sh
python3 "app/Local AI/flash_next_trial.py" stop
python3 "app/Local AI/flash_next_trial.py" start --engine stage
# Wait for /health, then collect the patched engine with bundling disabled:
python3 "app/Local AI/stage_rpc/benchmark.py" --label stage-off

python3 "app/Local AI/flash_next_trial.py" stop
python3 "app/Local AI/flash_next_trial.py" start --engine stage --stage-execution --stage-trace
# Wait for /health, then compare against the JSON path printed above:
python3 "app/Local AI/stage_rpc/benchmark.py" --label stage-on --compare /absolute/path/to/stage-off.json
```

To measure local copies independently, restart with:

```sh
python3 "app/Local AI/flash_next_trial.py" stop
python3 "app/Local AI/flash_next_trial.py" start --engine stage --local-rpc-copies
```

Add `--stage-execution --stage-trace` to test both features together. The
original engine remains the default; prototype flags are rejected with it.

The benchmark keeps at least 50K context allocated, uses uncached greedy
requests, separates warm-up, and covers an inventory, Python code, a follow-up
and a required tool call. It records actual launch settings, binary hash,
requests, outputs, server timings/errors, whole-interface Ethernet counters and
stage timing totals. It compares exact response content and parsed tool calls;
tool-call IDs are not semantic and are excluded. It does not execute tools.
All cases require exact output agreement by default. If an unchanged baseline
itself varies, `--strict-cases code,followup,tool` keeps those cases strict and
records the inventory's agreement without treating it as a pass/fail gate.
Use that only with the recorded baseline-repeat evidence; it is not a numerical
equivalence proof for arbitrary prose or a reason to ignore unexplained changes.
For speed comparisons across model reloads, use `--warm-each-case` on both runs:
it executes each exact workload once before the measured request, reducing
expert-weight file-cache differences that the short global warm-up can miss.
Whole-interface counters may include unrelated traffic. Allocating 50K context
does not validate throughput with 50K occupied tokens; use the existing
50,000-token probe separately for that.

To return to the standard trial:

```sh
python3 "app/Local AI/flash_next_trial.py" stop
python3 "app/Local AI/flash_next_trial.py" start
```

## Design references

Strata's [CPU/GPU expert cooperation](https://github.com/Niko1221/Strata/blob/main/docs/HOW_IT_WORKS.md)
motivates keeping memory movement and scheduling local to each host. Its
[cross-host proposal](https://github.com/Niko1221/Strata/issues/5298) also separates
stage execution from request routing. This prototype does not claim Strata's
expert-cache strategy or benchmark performance.

## Next milestones

1. Establish correctness and transfer/timing evidence for existing graph stages.
2. If serialization costs matter, cache prepared stage graphs on the worker;
   send changing activations separately, with explicit invalidation on graph or
   buffer lifetime changes.
3. Give each host an execution policy for its own CPU/GPU, with a memory budget
   for attention/state and frequently used experts. Compute uncached experts
   locally; avoid sending expert weights over Ethernet during generation.
4. Add concurrent local CPU/GPU expert execution only after the serial version
   has numerical checks and measurable cache/compute bottlenecks.

Keep model adapters, state schemas and kernels separate from the transport.
Qwen4 compatibility will depend on the released architecture and available
kernels, rather than a hardcoded assumption about the current model's dimensions.
