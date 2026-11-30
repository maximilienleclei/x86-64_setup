# Local models for the Deck and the MacBook — November 29, 2026

Goal: one usable local model on each of the two small machines, standalone (no
desktop or Legion needed), measured with the same v5 suite as the other presets
(code, edit, shell, forced tool call, cached tool follow-up; two rounds; one
correction allowed per answer; an append-only conversation with a filled prefix).
Raw summaries: [small-hosts-results.json](small-hosts-results.json).

## Machines

| | Deck | MacBook |
| --- | --- | --- |
| CPU | Zen 2, 4 cores / 8 threads | i5-7360U, 2 cores / 4 threads |
| GPU | Van Gogh RDNA 2 APU, RADV Vulkan | Iris Plus 640 (no Vulkan driver installed: CPU only) |
| Memory | 16 GB LPDDR5 shared (14.5 GiB visible; GPU limit 1 GiB VRAM + 7.2 GiB GTT) | 8 GB LPDDR3 |
| Engine | llama.cpp v1.1.0 `074f1f3`, Vulkan | llama.cpp v1.1.0 `074f1f3`, CPU |

Both run with the desktop session open. Each must keep the usual 3 GiB of RAM
available; there is no separate VRAM check on shared memory.

## Retained presets

| Preset | Decode tok/s | Prefill tok/s | Corrections | Lowest available RAM |
| --- | --- | --- | --- | --- |
| `deck-qwen-4b-64k` (Qwen3.5-4B Q4_K_M) | 18.4–18.7 with 8K occupied (20.8 empty) | 190 on the 8.4K prefix | 1 (2 when empty) | 9.2 GiB |
| `deck-qwen-9b-64k` (Qwen3.5-9B Q4_K_M) | 11.3–11.4 with 8K occupied (11.8 empty) | 113 on the 8.4K prefix | 0 | 7.0 GiB |
| `macbook-qwen-4b-16k` (Qwen3.5-4B Q4_K_M) | 4.1–5.0 empty, 3.0–3.7 with 4K occupied | 11–17 (12.8 on a 4.4K prefix) | 2 (1 with 4K occupied) | 4.4 GiB |

All answers passed the isolated checks and every follow-up reused its prefix
cache. 32K variants of both Deck models passed too and were not kept: 64K costs
no measurable speed and fits easily. The MacBook is below the 10 tok/s floor the
other presets meet; that is its hardware, and it is kept as an offline fallback.
Its prefill is the real limit: a 4.4K-token prompt took 5.7 minutes.

## Rejected

**Inkling 2 Mini (Deck, UD-Q2_K_XL, 9.1 GB).** Fully on the GPU it does not
load: the weights alone (8.5 GiB) exceed what the APU can address (1 GiB VRAM +
7.2 GiB GTT), and the kernel logs "Not enough memory for command submission"
followed by a lost device. Keeping the experts of the first 8 of 49 layers in
plain RAM (`--n-cpu-moe 8 --no-host --no-op-offload`; without the last two the
CPU copies still count against the GPU limit) loads it with 3.5 GiB of RAM left,
but it decodes at **3.1 tok/s** and prefills at 4–7 tok/s, with the GPU 100 %
busy at 1.0–1.2 GHz. Its graph has ~11,900 nodes per token (the looped middle
layers run three times), so Vulkan dispatch overhead dominates (~27 µs per node,
326 ms per token). Raising the GTT limit (a kernel parameter) would remove the
CPU split but not the dispatch cost. Worth retrying when upstream fuses the
looped graph. IQ3_XXS (11.7 GB) was downloaded but not tried, being larger.

**Gemma 4 E4B (MacBook, Q4_K_M, 5.0 GB).** Faster than Qwen on this CPU (prefill
~25 tok/s, decode ~5.3), but its code and edit answers failed the checks in both
rounds, even after the correction. Lowest available RAM 3.7 GiB.

**Spark-X2.6-4B (Deck, then MacBook; official `XHToken/Spark-X2.6-4B-GGUF`,
revision `9d71677`).** Tried later the same day after its maker's benchmarks
(BFCL v4 71.8, SWE-bench Verified 62.8, all self-reported). The official
"Q4_K_M" file is really Q8_0 plus BF16 (3.3 GiB, 6.36 bits per weight). It is a
36-layer model with mostly 512-token sliding-window attention, so its 64K cache
takes only 1.2 GiB. The engine reads it as is (`spark2_5` architecture). On the
Deck, with 8K tokens already in the window, it decoded at 17.2–18.1 tok/s and
prefilled at 186 tok/s, with 8.8 GiB of RAM left. Shell, tool-call and
follow-up answers passed. Code and edit answers failed in both rounds, even after
the correction: it skipped empty items (`80,,443`) instead of rejecting them, and
it compared range ends as strings. With thinking on (temperature 0, 6,000-token
limit), low effort never reached an answer. High effort passed the code task
after 2,300 tokens (2 minutes) and ran out on the edit. On the MacBook it
decoded at about 5 tok/s and prefilled at about 10 tok/s. That run was stopped
once the Deck result was known.

## Notes

- Qwen3.5's hybrid attention is slow on the MacBook's CPU (prefill half of
  Gemma's), fine on the Deck's GPU.
- The Deck's Vulkan build of llama.cpp v1.1.0 needs the `spirv-headers` package
  (now in `config/host/deck.toml` with `vulkan-headers` and `shaderc`). Until the
  Deck is rebuilt, a local copy of SPIRV-Headers under
  `/home/max/app/Local AI/llama.cpp/spirv-headers` was used for the build.
- Not tried: MTP drafting for Qwen3.5.

## Later the same day: reserves, and the MacBook's Intel GPU

The user lowered the RAM reserve to 1.5 GiB on the Deck and 1 GiB on the MacBook
(desktop and Legion keep 3 GiB). Every measurement above stays within them.

**Vulkan on the MacBook's Iris Plus 640 (rejected).** Tested with Mesa's ANV driver
(`vulkan-intel` 26.3.1-5, matching the installed Mesa, unpacked privately) and a
Vulkan build of the same llama.cpp v1.1.0. Prefill was faster (22 tok/s against
15.5 on the CPU at 2.3K tokens, 24.6 on a 4.4K prefix), decode the same (~4.4).
It costs ~4 GiB of unreclaimable RAM (weights copied into GPU buffers instead of a
reclaimable file mapping), leaving ~1.7–2.0 GiB available. The short suite passed,
but **output is garbage beyond ~1–2K tokens of context**: empty answers or repeated
`#` from 2.3K tokens on, with flash attention on (Q8 or F16 KV, microbatch 512 or
1024); with flash attention off the GPU reset ("device lost"). The CPU passes the
same 4.4K-prefix suite, so the fault is in llama.cpp's Vulkan backend or ANV on
this Gen 9.5 GPU. The MacBook stays on the CPU.
