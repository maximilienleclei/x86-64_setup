# Flash-Next IQ4_XS hardware trial

This is an isolated experiment, separate from the existing `llm` profiles. It
uses desktop's CPU/Vulkan GPU and Legion's CPU/CUDA GPU, shared Q4_K_M MTP,
and a 51,200-token context. The lookup table is read on demand from desktop's
NVMe. The original CPU-output configuration completed the full-context test below on
2026-11-05; subsequent tuning and its validation limits are described separately.

## Measured result

The original full-context configuration uses batch 512/microbatch 256, Q8_0 main KV caches,
shared Q4_K_M MTP with two draft tokens, and one conversation slot. The 48 trunk
layers are split into 17 local CPU-assigned layers, 8 Vulkan layers, 7 remote
CUDA layers, and 16 remote CPU layers. The shared draft head runs on Vulkan.
Backend scheduling can also offload individual operations; this is the model
placement, not a claim that every operation stays on its assigned device.

| Test | Prompt tokens | Generated tokens | Prompt tok/s | Generation tok/s | Accepted draft tokens |
|---|---:|---:|---:|---:|---:|
| Initial batch 128/microbatch 32 | 1,071 | 128 | 17.60 | 7.53 | 68 / 116 |
| Batch 256/microbatch 128 | 1,071 | 128 | 27.93 | 8.07 | 67 / 117 |
| Original full-context batch 512/microbatch 256 | 50,047 | 256 | 58.42 | 8.17 | 151 / 205 |

The original full-context run processed 50,303 total tokens without truncation. Uncached prompt
processing took 856.72 seconds (14.28 minutes); generation took 31.23 seconds.
It used a synthetic repository inventory, temperature 0.6, seed 42, thinking
disabled, and no prompt reuse. These measurements do not evaluate coding quality
or establish a general speedup from MTP versus an otherwise identical run.

Afterward, a separate OpenAI-compatible tool-call request correctly returned
`lookup_symbol` with JSON arguments `{"name":"parse_settings"}`. No tool was
actually executed. Both service cgroups reported zero OOM events/kills; sampled
AMD counters reported zero VRAM spill. The memory limits did trigger cache
reclamation, so they should not be read as unused RAM headroom. Near the end of
testing the desktop had about 951 MiB VRAM free and Legion had 1,175 MiB free.

Raw probe responses, telemetry, logs, and checksums remain under
`/home/max/app/llm/flash-next` outside Git. A five-second prefill sample measured
13.83 MiB/s received and 18.65 MiB/s transmitted on the direct 2.5 Gb/s link;
bandwidth was not saturated during that sample. RPC latency was not isolated.

## Speed tuning on the existing hardware

The current default moves `output.weight` to Vulkan0 and removes the service's
host-memory caps. Swap remains disabled for both trial services; Linux can reclaim
mmap file-cache pages normally. The shared MTP module reuses this output head, so
keeping it on the AMD GPU reduced draft-head time in profiling. End-to-end
throughput still varies; the best short result was not reproduced on every run. IQ4_XS, two-token MTP drafting,
51,200 context, and the trunk layer split remain the same.

Short uncached probes used 303 prompt tokens and 256 generated tokens,
temperature 0.6, seed 42, and thinking disabled:

| Experiment | Generation tok/s | Result |
|---|---:|---|
| Original CPU output head, two drafts | 10.52 | Short-context baseline |
| GPU output head, no host-memory caps | 11.18 | Best short-probe result; retained placement |
| Restored configuration, first probe after reload | 8.25 | Error-free; 65% draft acceptance |
| Restored configuration, warm repeat | 10.40 | Error-free; 80% draft acceptance |
| Eight draft tokens | 5.70 | Rejected; lower acceptance |
| Force CPU-assigned operations onto CPU | 10.48–10.89 | No useful gain |
| Native CPU threadpool on Legion | 9.46 | Rejected; original OpenMP runtime restored |
| Newer upstream runtime, shared MTP compatibility port | 10.60 | No useful gain; not retained |

These results do **not** establish an 8.17-to-11.18 improvement at 50K occupied
context: the 8.17 measurement used the full context, while the tuning probes
used short prompts. The revised default has 51,200 context allocated but has
not repeated the original 50,000-token probe. Sampling and different generated
text also make small differences between short probes inconclusive.

An additional upstream GPU expert-cache experiment initialized caches on both
GPUs, but prompt processing caused large expert-weight transfers over Ethernet.
It was stopped without a usable benchmark and is not part of the retained
configuration. The tested upstream revision was
`ggml-org/llama.cpp@e30ad80fd7fa09a858bf8b8f4118e6479809486e` with private
compatibility patches under the disposable trial directory.

No tested configuration reached 20 tok/s with IQ4_XS, MTP, and 50K context.
This is a measured limit of these experiments, not proof that future software
cannot improve it. A lower quantization or a smaller model would be the next
experiment if more speed matters more than retaining IQ4_XS. No lower quant was
downloaded or silently substituted. Pi and the standard Qwen profiles are unchanged.

Probe JSON now records the runtime executable, placement and draft settings,
label, temperature, and server errors observed during the request. Runs with
server errors fail the probe and should be excluded from comparisons. Older
probe files predate that error field.

## Reproduce

The opt-in [RPC host-stage prototype](../../app/llm/stage_rpc/README.md) has separate builds,
tensor integration checks and a paired model benchmark. It is an experimental
extension; the commands below continue to use the standard engine by default.
The subsequent [hybrid placement experiment](HYBRID_PLACEMENT.md) changes GPU/CPU
placement and drafting; its results are separate from the original measurements.

From this repository on desktop:

```sh
python3 app/llm/flash_next_trial.py prepare
python3 app/llm/flash_next_trial.py start
python3 app/llm/flash_next_trial.py status
python3 app/llm/flash_next_probe.py --tokens 1024 --generate 128
python3 app/llm/flash_next_probe.py --tokens 50000 --generate 256
python3 app/llm/flash_next_trial.py stop
```

Preparation downloads approximately 95.6 GB, verifies SHA-256 checksums, builds
an isolated Vulkan server, and transfers the same source to Legion to build its
CPU/CUDA RPC server. It requires the usual llama.cpp build dependencies on both
machines and the existing Ethernet/SSH pairing. The existing engine builds are
preserved. Artifacts are disposable under `/home/max/app/llm/flash-next` on each
host; the helper's `prepare` action reconstructs them.

The pinned experimental engine is
`danielhanchen/llama.cpp@6fcaa16f4b360649933a54d1f91ad40ed35c0e11`
from `qwen4exp/mtp`. Model files are pinned to
`unsloth/Qwen3.8-Flash-Next-GGUF@d96201194f103c906994f283f504209dc8d2a10c`.

The local endpoint is `http://127.0.0.1:8081/v1`, alias `flash-next-iq4-xs`.
The dedicated RPC endpoint is `10.42.0.2:50053`. This trial does not change Pi's
configuration or make `llm stop` control these separate services; use the trial's
`stop` action. Stop any other inference workload before starting it.

The trial disables swap for its services, the prompt cache, and context
checkpoint cache. It leaves host memory under normal Linux management;
this does not guarantee every workload fits. Automatic fitting is disabled so
it cannot silently reduce context. The original full-context measurement used
23 GiB service caps; those caps were removed during subsequent tuning.

To reproduce the original output placement, add `--output-device CPU` to `start`.
The retained default uses `--output-device Vulkan0`. The optional `--draft-tokens`,
`--rpc-threads`, and `--cpu-ops` flags support controlled comparisons; deeper
MTP drafting and forced CPU operations did not improve the tested workload.

Logs are `/home/max/app/llm/flash-next/server.log` on desktop and
`/home/max/app/llm/flash-next/rpc.log` on Legion. Probe results are written beside
the desktop log. A startup success alone does not validate 50K occupied tokens;
the 50,000-token probe exercises that case separately.

Sources: [Unsloth Flash-Next guide](https://unsloth.ai/docs/models/qwen3.8-next),
[GGUF repository](https://huggingface.co/unsloth/Qwen3.8-Flash-Next-GGUF).
