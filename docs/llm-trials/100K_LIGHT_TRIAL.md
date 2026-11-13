# Generation with 100K allocated and about 4K occupied — 2026-11-05

With about 4K input tokens, IQ4 measured **24.44 coding / 17.40 prose tok/s**.
XL measured **10.89 prose tok/s**; coding ranged from **11.50 on the initial
request to 17.12 on a warmed regeneration**. The warmed XL answer matched its
occupied-100K control exactly.

Both models keep 102,400 context allocated, Q8 main KV, shared Q4_K_M MTP3,
lossless stage RPC, AMD high, CUDA graphs and two live checkpoints. The synthetic
inventory document is shortened to 4,096 tokens. This gives 4,143 input tokens
for prose and 4,200 for the complete coding question, rather than occupying the
whole window. The complete answers end with less than 5K context occupied.

## Initial measured results

| Quant | Prose tok/s at about 4K input | Complete code tok/s at about 4K input | Earlier prose at 100K input | Earlier code at 100K input |
|---|---:|---:|---:|---:|
| Q4_K_XL | 10.89 | 11.50 | 8.93 | 13.79 |
| IQ4_XS | 17.40 | 24.44 | 13.29 | 19.96 |

The exact prose workload is warmed once, then measured with prompt reuse
disabled, temperature 0.6, seed 42 and 256 output tokens. Coding follows by
editing the question over the retained inventory; it uses temperature 0, seed
42, a 900-token cap and must produce complete Python with a normal stop.
Both coding requests reuse 3,883 input tokens and process 317 new ones.
Generation throughput is reported separately from this prefill.

XL produced 713 coding tokens, versus 449 in its earlier occupied-100K test.
IQ4 produced 599, versus 608 in its occupied-100K test. The answers and routed
expert activity can differ with the input document, and the earlier full
100K prose request was not preceded by an exact-request warm-up. These are
practical workload observations, not an isolated measurement of the cost of
attention or an identical-output comparison across context lengths.

IQ4 improved coding throughput 22.5% and prose 31.0% relative to its earlier
occupied-100K examples. XL prose improved 21.9%, while its initial coding run
was 16.6% slower. The smaller occupied context did not guarantee a faster code
answer in this measurement. An exact-request coding repeat was therefore
scheduled to check warm-up effects rather than discard the unexpected result.

## XL exact-request repeat

The same 4,200-token coding input was retried after a fresh XL load: one cold
request to warm the exact coding workload, followed by a measured regeneration.
Both retain 102,400 allocated context and the same placement. The regeneration
reused 4,196 input tokens, processed four new ones and generated 449 complete
Python tokens at **17.12 tok/s**. There were no server errors, and the answer
matched the earlier occupied-100K coding answer byte for byte. Both repeat
answers passed Python syntax parsing.

The warm-up answer had 461 tokens and ran at 15.79 tok/s; the initial coding
request after prose had 713 tokens at 11.50 tok/s. The identical input did not
produce identical answers across these different state/warm-up conditions.
All results are retained. The 17.12 result is a warmed regeneration, not a
replacement for the initial 11.50 result or a universal speed guarantee.
It is 24.2% faster than the earlier 13.79 tok/s occupied-100K example, with a
matching output, though context length and warm-up/cache conditions still
prevent attributing that whole difference to attention alone.

The measured regeneration read 11.90 GB from storage despite its short input
and extensive prompt reuse. Smaller occupied context does not eliminate XL's
memory and paging constraints. Storage counters include lookup reads and
computational weight paging and do not directly measure storage wait time.

The balanced IQ4_XS/MTP3 profile was restored to 51,200 context after testing,
with health, context/model and a generated `READY` response checked.
No normal `llm` or Pi configuration was changed.

## Placement

Each quant retains the placement used for its occupied-100K test. IQ4 uses
GPU experts 7,6. XL additionally puts down tensors 18,29,30 on CPU and relocates
layer 47's experts from Legion CPU RAM to desktop CPU RAM. Merely using a short
prompt does not undo the memory allocation or the placement needed to support
100K later in the conversation.

The original [XL 100K report](XL_100K_TRIAL.md) and
[IQ4 tuning report](TUNING_2026_11_05.md) give the occupied-context controls.
Compact [records](100k-light-results.json) retain warmed and measured prose,
complete-code timings, input hashes, memory snapshots and restoration checks.
Raw prompts, generated text and logs remain under `/home/max/app/llm/flash-next`.
