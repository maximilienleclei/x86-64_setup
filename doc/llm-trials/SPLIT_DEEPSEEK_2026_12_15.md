# DeepSeek-V4.1-Flash-1214 on the desktop and Legion — night of December 15, 2026

> **Replaced the same day.** The llama.cpp engine described below gave way to Strata's DeepSeek engine, split the
> same way. The preset is now `ds4.1_748b-iq2xxs-128k`; the two below are gone. What changed is in the next section.
> The next day's work (faster prompts, UD-Q2_K_XL, 1M of context): [the third round](SPLIT_DEEPSEEK_2026_12_16.md).

## The second engine (morning of December 15)

Asked for: as fast as possible on the best quant possible. Result: UD-IQ2_XXS (unsloth's mean of 6 benchmarks 86.6;
IQ1_M 85.6, IQ1_S 83.5, full 87.7) at 21.6 tok/s through the API; UD-IQ1_S on it gave 23.1 in the benchmark where
IQ2_XXS gave 20.7, so it was not kept. UD-Q2_K_XL (87.5) mixes expert types the engine does not take: not tried.

Six prompts, 120-200 tokens each, greedy. Runs of one setting differ by about 5 % (up to 10 %), and the settings were
tuned on these same prompts. Steps below 10 % are therefore weak evidence.

| Step | Quant | tok/s |
| --- | --- | ---: |
| Strata's engine split in two, its own expert handling | IQ1_S | 15.2 |
| One VRAM pool, pinned RAM, two SSDs (`ds4_tiers.hpp`) | IQ1_S | 20-22 |
| Fewer guesses, and a few reader threads only for them | IQ1_S | 25-26 |
| The same on the better quant | IQ2_XXS | 16.8 |
| Second SSD's copy, the prompt path's VRAM given to experts | IQ2_XXS | 19.3 |
| The waiting machine computes a share (16.5 without it, same settings) | IQ2_XXS | 20-22 |

- **Limits now**: Legion's RAM bandwidth (its CPU reads 61 of 63 GB/s) and SSD; the dense part runs at the Radeon's
  memory bandwidth. The desktop's CPU kernels for IQ1_S rows reach 24 of 57 GB/s: room left there.
- **Prompts**: one chunk of up to 8,192 tokens, both SSDs, experts with 24 rows or more as FP16 products: 8,000
  tokens in 23 s (130 tok/s before). Short prompts still cost seconds: most experts are read once.
- **Last 512 rows through layers 21-39**: six prompts of 5,000 tokens, same top token in all, mean KL 0.002.
- **Look-ahead**: the next layer's router on this layer's input finds 73-86 % of the picks in its 8 best guesses; a
  fitted rank-128 correction makes the first guess of a cold expert right 92 % of the time instead of 54 % (layers
  0-19). In tok/s it gave 22.0 against 21.0: within the noise.
- **CUDA deadlocks** met: code loaded on a kernel's first use, or the BLAS's start, while a kernel waits for a copy.
  Hence `CUDA_MODULE_LOADING=EAGER` and the warm-up at load.
- **The n-gram table**: first UD-IQ1_S's (IQ4_NL, 111 GB), then UD-Q8_K_XL's (MXFP8, 203 GB). No difference was
  measured: over 7,967 tokens of prose, documents and code the mean loss is 1.0244 and 1.0246 (the same run twice)
  with IQ4_NL and 1.0230 with MXFP8, +-0.0026. Kept for its precision; it costs only disk.
- **Not done**: images; more than one request at a time; a soak test.

## The first engine

Request: run [DeepSeek-V4.1-Flash-1214](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214) on both
machines over the cable, from [unsloth's GGUFs](https://huggingface.co/unsloth/DeepSeek-V4.1-Flash-1214-GGUF) or
[the Basalt pack](https://huggingface.co/jesdga/DeepSeek-V4.1-Flash-1214-Basalt), and get all the speed the
hardware has. Result: two presets on Legion, `ds4.1_748b-iq1s-128k` at 20 tok/s and `ds4.1_748b-iq1m-128k`
at 16. Numbers: [split-2026-12-15-results.json](split-2026-12-15-results.json).

## Why a new engine

| | |
| --- | --- |
| The model | 40 layers of 384 experts, 6 used per token; hidden size 5,120 |
| UD-IQ1_S | 122 GB, of which experts 115 GB (6.9 MB each in layers 0-19, 7.7-9.1 MB after), and a 111 GB n-gram table read by row |
| Memory for it | Legion 12 GB of VRAM and 31 of RAM, the desktop 16 and 31; about 25 and 32 GiB of it end up holding experts |

- **Basalt** runs this model, on NVIDIA Blackwell cards of one machine. The desktop's card is AMD.
- **llama.cpp's RPC** loads every tensor into a device's or a server's memory: it does not fit.
- llama.cpp has the model, and an expert cache that reads misses from the SSD, but with no RAM tier
  when the model is larger than the RAM, and on one machine.

So `split_engine.patch` adds to llama.cpp (`0da2b84`): the split by layers, the expert tiers, loading ahead.

## The split

The boundary is layer 20. The model's layers share context caches made by layers 2, 8, 14 and 20, and from 20
on they read nothing older: one tensor of 20,484 floats a token crosses the cable, once a step. Every change
of Legion's cache (removals, rollbacks of rejected drafts, saved states) is replayed on the desktop. A model
of random weights with the same structure gives the same tokens split and whole, through every tier setting
tried; with experts of mixed types one near-tie falls the other way, as it does between the two GPUs.

## What the hardware does

| | Measured |
| --- | --- |
| Legion's SSD (Samsung, PCIe 5, LUKS) | 11.6 GB/s reading experts (2.3 MB blocks), 7.2 one at a time |
| Desktop's 1 TB SSD (Kingston NV3, not encrypted) | 6.1 GB/s; 4 KB blocks 2.1 GB/s |
| Desktop's 2 TB SSD (Kingston NV3, LUKS) | 4.4 GB/s; 4 KB blocks 1.2 GB/s |
| Both of the desktop's | 8.6 GB/s |
| The cable | 2.5 Gb/s; a step needs 0.3 ms a token of it, and one round trip (0.5-0.7 ms) |

So the desktop's layers are on both its SSDs, each read going to the one that would end it first; the n-gram
table stays on the 2 TB one (48 rows a token).

## What made it faster

Tokens a second while generating, the same six answers unless said:

| Step | tok/s |
| --- | ---: |
| First working version | 12.5 |
| Experts remembered for 32 tokens in VRAM, not 256: hits 71 → 82 % | 13.4 |
| The CPU writes experts into the desktop's VRAM itself (resizable BAR), larger caches | 13.9 |
| Clocks held up (one repeated prompt) | 15.2 → 20.4 |
| DSpark drafts, up to 5, kept above a confidence of 0.5 | 18.7 (three answers; 15.0 without) |
| Final, at 128K of context | 19.8, 20.1 |

- **Clocks** were the largest single gain. The GPUs work a few ms at a time; Legion's stayed at 1,250 of its 3,090 MHz and
  9,001 of 14,001 for its memory. The floor (2,300 MHz) is within the card's range; it drew about 75 W at 56 °C.
- **A 1.5 KB write cost 9.7 ms a step** on the desktop: Vulkan staged it and waited for the GPU, once a layer.
- **Guessing the next experts.** The state of a layer put through the next layer's router names 60 % (desktop) and 77 %
  (Legion) of the experts missing from VRAM among its 8 first choices. Following only the likely ones pays; following
  all of them was slower (the SSDs were kept from the reads that were needed).

Prompts: 1.6K tokens went from 96 to 160 tok/s, 9.6K (16K of context, batches of 4,096) from 119 to 357. A batch
needs most experts whatever its size, so larger ones are faster, but at 128K of context a batch of 2,048 reserves
2.5 GB of VRAM for attention masks: the presets use 1,024, and read 55K tokens at 190 tok/s.

## NVFP4 and its relatives

Blackwell's FP4 units do help: with the kernels built for them (`120a`), DeepSeek's drafter, whose experts are MXFP4, takes
8.9 ms a step instead of 10.3. But this model is limited by moving weights, not by computing, so fewer bits beat a faster format:
with its experts in Q2_K the drafter takes 7.5 ms, is accepted as often on the first token (87 against 86 %; 47 against 54 on the
second) and leaves 2.5 GB to the model. The model's own experts in FP4 are about 300 GB. Not tried: the attention in NVFP4
(about 1 ms of 135 a step, by its size).

## Tried and dropped

- **More frequent submissions to the desktop's GPU** (10 to 100 operations): no difference.
- **Loading ahead from a token's history**, while the other machine computes: the experts a token used before are 8 % right for
  those on the SSD.
- **A split elsewhere**: at layer 14 Legion would hold less of its part; at 24 the two would even out (estimated, not built).
- **Larger guesses, 32 or 48 reading threads**: no gain, or slower.

## Limits

- Where a step of 3.4 tokens goes (about 140 ms): the desktop 72 (25 waiting for experts), Legion 62 (about 14 waiting, about 20
  copying from RAM), drafting 7.
- The answers are a 1-bit quant's: see unsloth's benchmarks in the README. IQ2_XXS (165 GB) was not tried.
- Text only. One conversation at a time.
- While it runs, the desktop keeps about 4.5 GB of RAM and 0.5 GB of VRAM for everything else: a game does not fit beside it.

## Left on the machines

`split/` on both (models: 275 GB on Legion and 316 GB on the desktop for the two quants, whose n-gram table is one file there), the
copy on the 1 TB SSD (54 GB, in `llm-v41/`), and `v41/`: the engine's Git history (`src/llama.cpp`, branch `v41-stage`,
on the desktop) and the trial tools. `v41/` can go.
