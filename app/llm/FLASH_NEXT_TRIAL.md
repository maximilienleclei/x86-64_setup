# Flash-Next IQ4_XS hardware trial

This is an isolated experiment, separate from the existing `llm` profiles. It
uses desktop's CPU/Vulkan GPU and Legion's CPU/CUDA GPU, shared Q4_K_M MTP,
and a 51,200-token context. The lookup table is read on demand from desktop's
NVMe. This configuration completed the full-context test below on 2026-11-05.

## Measured result

The final configuration uses batch 512/microbatch 256, Q8_0 main KV caches,
shared Q4_K_M MTP with two draft tokens, and one conversation slot. The 48 trunk
layers are split into 17 local CPU-assigned layers, 8 Vulkan layers, 7 remote
CUDA layers, and 16 remote CPU layers. The shared draft head runs on Vulkan.
Backend scheduling can also offload individual operations; this is the model
placement, not a claim that every operation stays on its assigned device.

| Test | Prompt tokens | Generated tokens | Prompt tok/s | Generation tok/s | Accepted draft tokens |
|---|---:|---:|---:|---:|---:|
| Initial batch 128/microbatch 32 | 1,071 | 128 | 17.60 | 7.53 | 68 / 116 |
| Batch 256/microbatch 128 | 1,071 | 128 | 27.93 | 8.07 | 67 / 117 |
| Final batch 512/microbatch 256 | 50,047 | 256 | 58.42 | 8.17 | 151 / 205 |

The final run processed 50,303 total tokens without truncation. Uncached prompt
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

## Reproduce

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

Each service is limited to 23 GiB of host memory with swap disabled for that
service. This bounds the experiment's host-memory consumption; it is not an
assertion that every allocation or a full-length conversation will fit. The
trial disables the 8 GiB prompt cache and context checkpoint cache to preserve
memory. Automatic fitting is disabled so it cannot silently reduce context.

Logs are `/home/max/app/llm/flash-next/server.log` on desktop and
`/home/max/app/llm/flash-next/rpc.log` on Legion. Probe results are written beside
the desktop log. A startup success alone does not validate 50K occupied tokens;
the 50,000-token probe exercises that case separately.

Sources: [Unsloth Flash-Next guide](https://unsloth.ai/docs/models/qwen3.8-next),
[GGUF repository](https://huggingface.co/unsloth/Qwen3.8-Flash-Next-GGUF).
