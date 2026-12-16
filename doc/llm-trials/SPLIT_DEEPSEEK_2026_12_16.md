# DeepSeek-V4.1-Flash-1214 on two machines, third round — December 16, 2026

Asked for: all that is left to gain on the split setup, a higher quant if the loss is small, and the largest context.
Before: [the split report](SPLIT_DEEPSEEK_2026_12_15.md) (its second engine, UD-IQ2_XXS at 128K).

Every time below is from a cold page cache. The earlier runs repeated their prompts, whose n-gram rows were then in RAM:
a new prompt of 8,000 tokens waited up to 6 s for them, and no earlier measurement showed it.

## Result

| | Before: IQ2_XXS, 128K | IQ2_XXS | **UD-Q2_K_XL** |
| --- | ---: | ---: | ---: |
| unsloth's mean of 6 benchmarks (full model: 87.7) | 86.6 | 86.6 | **87.5** |
| A prompt of 400 tokens | 9.0 s | 3.7-4.1 s | 5.2-5.6 s |
| 1,600 | 12.4 s | 5.9 s | 7.7-8.2 s |
| 8,000 | 27.6 s | 11.8 s | 15.6 s |
| 120,000 | – | – | 159 s |
| Answers through the launcher, six kinds (tok/s; other questions than the day before's 21.6) | – | 18.0-19.1 | 15.1-15.9 |
| Answers, five prompts of code and text, 160 tokens (tok/s) | – | 16.2-18.4 | 13.5-14.7 |
| Context | 128K | 1M | 1M |

A fact hidden near the start of 120,000 and of 300,000 tokens was found (answers then at 11 tok/s; the 300,000 were read
at 494 tok/s, before the last two prompt changes below).

## Prompts

What took the time was not what it seemed. In order of gain, for 8,000 tokens (27.6 s) and 400 (9 s):

| Change | What it did |
| --- | --- |
| The attention on the Radeon's matrix cores (`sparse_attn_wmma_kernel`, in the engine but off) | 6.4 s → 1.0 s at 8,000. It had a bug: below 16 keys it multiplied by what lay in its memory, so the first 15 tokens of a conversation could be NaN. Fixed, and its FP16 queries and weights now go in two parts each: within 1e-6 of the scalar kernel |
| n-gram rows read 64 at once, not 8, and each of their two layers waits for its own only | 6 s → 0 at 8,000 |
| Attention slabs of 2,048 rows, not 256 (weights are decoded once a slab), in memory the experts lend for a prompt | 3.2 → 1.4 s at 8,000 |
| Rows the head only needs the compressed context of cross the cable as 10 KB, not 80 | 2.2 → 0.3 s at 8,000 |
| 128 rows through layers 21-39, not 512: DeepSeek's own number; from prompts of 160 tokens, not 768 | 9.2 → 7.4 s at 400; 5.9 → 4.9 s at 280 (UD-Q2_K_XL, with the rest) |
| The decode's look-ahead names the next layer's experts for prompts too, so reads never pause (93 % of them are used) | 7.4 → 6.4 s at 400 |
| **The waiting machine reads and computes a share of each layer's experts**, told a layer ahead which; up to 2,048 tokens (past that the activations take longer on the cable than the work saves) | 5.6 → 4.1 s at 400 |
| Legion reads 10 files' parts at once, not 32: past 40 MB in flight what dm-crypt decrypts no longer fits the L3 (10.5 against 8 GB/s) | 0.4 s at 400 |
| Chunks of 16K on the desktop, 8K on Legion (each chunk reads the experts anew) | 221 → 188 s at 120,000 |
| Busy experts of the mixed layers (below) as one product | 184 → 159 s at 120,000 |

**Quality**: the last token's distribution of 18 prompts against an exact read (no shortcut, every row through every layer).
KL 0.005 for the 128 rows alone, 0.014 on six prompts with the shared work; only computing the same prompt in other
chunks gives 0.007. One prompt (two words at 44 and 43 %) moves by 0.2 with any change, the scalar kernels' included.
With UD-Q2_K_XL all together: median 0.010, mean 0.026, on the prompts the exact run got through in 4 minutes. The two quants differ by 0.11 and 0.22.

## Cancelling a prompt

Three faults, the first two older than this round: after a cancelled prompt
- Legion no longer waited for the desktop's half of the next answer;
- the GPU's table still named experts whose memory the prompt had used, so a short question gave NaN and was refused, until a long one repaired it;
- reads still on their way could land in memory given back.

Checked with 14 cancels from 0.3 to 9 s into prompts of 400 to 8,000 tokens, each followed by a short and a long question.

## UD-Q2_K_XL

200 GB of weights against 165. Seven of its layers have MXFP4 `down` matrices beside IQ2 `gate` and `up`, which the engine refused: each
kind now gets its own activations, on the GPUs and the CPU. Answers are about a fifth slower: each expert is larger, so fewer
fit in memory and each miss takes longer. UD-IQ3_XXS and up were not tried: at most 0.2 points are left.

The copy on the desktop's 1 TB SSD is this quant's now (14.7 against 12.2 tok/s without it). It holds 76 of the 88 GB of the desktop's layers: more
would leave less than 40 GiB free. IQ2_XXS runs without: the same speed for answers, prompts of 400 tokens 4.9 s instead of 4.1.

## Context

The cache is small (compressed keys and values in FP4, shared between layers): 1M tokens, the model's limit, take 0.6 GB on the
desktop and 0.4 on Legion, about 56 and 37 experts. Answers at 128K, 512K and 1M: 13.2, 12.7 and 13.2 tok/s.

## The look-ahead, fitted anew

99,000 tokens of code, documentation, licences and six languages read by UD-Q2_K_XL (21 GB of dumps a machine, 11 minutes; 26,000 before).
On the tenth held out, the next layer's experts guessed right: desktop 68.5 % (the old fit 65.5, the routers alone 59.5), Legion
82.2 % (80.7, 78.0). In tok/s the difference is within the noise.

## Where the rest is

- **Answers** wait for the SSDs and for Legion's RAM; a read asked for now takes 5-7 ms because several are, not because one is slow
  (1.7 ms for 12 MB). More RAM is what would help.
- **The desktop serves Legion's layers from one SSD** (4.7 GB/s; Legion's reads 10.5): a copy of them on the 1 TB one would take 103 GB more.
- **Letting the two machines' turns overlap** (guessed at 10 % at most) was left: complex, and wrong answers if it goes wrong.
- Speeds vary by 6 % between runs, more when the desktop's 2 TB SSD has been busy for minutes. Legion must be in max-power (the launcher
  does it): in balanced its GPU stops at 60 W.
