# The desktop's own model: Strata 0.2.32 and more experts in VRAM — December 16, 2026

Qwen4-35B-A3B UD-Q4_K_XL on the RX 7800 XT, from 107 to 122 tok/s (+14 %) with the same files and answers of the same quality,
and a second preset with 256K of context.

Measured with six questions (prose, code, a proof, French, an edit of a file, JSON), each twice, up to 400 or 600 tokens, greedy, no
thinking; the mean of the six. Runs of one setting differ by about 2 %. The desktop did nothing else.

| Setting (each alone, unless said) | tok/s |
| --- | ---: |
| Strata 0.2.26 (engine 0.1.74), as it was | 106-109 |
| Strata 0.2.32 (engine 0.1.81) | 110 |
| + no unpacked copies of the dense weights (`STRATA_Q8_PACKED=0`: 713 more experts in VRAM) | 115 |
| + none of the output head's (`STRATA_Q6_PACKED=0`: 200 more) | 114 |
| + both | 117 |
| + drafts of 4 tokens (2: 100, 3: the default) | 114 |
| + 16K tokens of the context cache in VRAM, not 32K | 112 |
| All of these | 121 |
| All, and the engine choosing the length of each draft (`STRATA_Q4_DYN_DRAFT_K=1`) | **121-123** |

Prompts: 7K tokens at 2,100-2,400 tok/s and 59K at 2,400-2,600 (before: 2,100-2,300 and 2,450).

The engine keeps 4,005 of the model's 10,240 experts in VRAM by default, 5,000 with these settings; an expert that is not there is computed on the
CPU. It moves the ones in use into VRAM as it answers (hits: 49 % at the start, 82 % in code, 92 % in prose).

Not kept:

- **Clocks held up** (DeepSeek's largest gain): 104-105 against 109. This engine keeps the GPU busy; the CPU's preference alone changes nothing.
- `STRATA_PCIE_FAST_LINK=1` (+18 to 57 % on other 16 GB cards, says its release): 84.
- Other rhythms of moving experts: 113-118; none: 96. Drafts of 5: 120. A smaller VRAM reserve (1,152 MiB): 121.5, and 490 MiB free instead of 870.
- **512K of context**: 5.2 GB of RAM for the cache, and the desktop swapped. 256K takes 2.6 GB, 1.3 more than 128K, at the same speed: a fact hidden
  in 250,925 tokens was found (read at 2,248 tok/s, answered at 77). With a browser open the 128K preset leaves more room.

Smaller builds of the model exist since (ISTA-DASLab's GSQ-RCO, 14 to 21 GB against 24). Not tried: by Strata's measure they answer like the full model
less often (97.1 % of the top tokens for the largest, 97.7 % for this one).
