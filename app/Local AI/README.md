# Local inference on every machine

Local models run on desktop (AMD GPU, Vulkan), on Legion (NVIDIA GPU, CUDA), on
both joined by a direct Ethernet cable (the `legtop` target), and on their own on
the Deck (APU, Vulkan) and the MacBook (CPU only). Each machine offers one target:
the desktop offers legtop while the cable to Legion is plugged (the interface
holding its link address has carrier) and its own presets otherwise; Legion, the
Deck and the MacBook offer only their own. You use them through
Pi: selecting a preset in `/model` loads it, and closing the last Pi session stops
it ([Pi's README](../Pi/README.md)). The OpenAI-compatible API is always at
`http://127.0.0.1:8080/v1`.

## The controller

`llm.py` is the engine behind Pi. There is no `llm` shell command; for diagnostics
run it directly (or `python3 "app/Local AI/llm.py"` from the checkout):

```sh
LLM=/usr/local/lib/x86-64-setup-llm/llm.py
python3 $LLM profiles                          # this machine's presets, fastest first
python3 $LLM status                            # processes and GPU headroom on both hosts
python3 $LLM start 3.8_27b-iq3xxs-128k --dry-run  # resolved settings, starts nothing
python3 $LLM start 3.8_27b-iq3xxs-128k           # what Pi's /model does
python3 $LLM stop
python3 $LLM update                           # rebuild the pinned engine
```

## Presets

A preset name (`<model>-<context>k`, the machine's current target implied) fixes the machine, model, quantization,
context, MTP depth and tensor placement together; it is the only way to choose any
of them. There is no default preset. Names are case insensitive and the `k` suffix
is optional. K is 1,024 tokens, shared by input and output.

| Target | Model | Context | MTP | KV cache | Coding tok/s (empty; with 8K in context) | Same top token as Q8_0 |
| --- | --- | --- | --- | --- | --- | --- |
| desktop | `3.8_27b-iq3xxs` | 128K | 2 + n-gram | Q4 | 77.1; 86.9 | 93.9 % |
| desktop | `3.8_27b-q3kxl` | 64K | 2 + n-gram | Q4 | 77.3; 51.7 | 96.0 % |
| desktop | `4_35b-q4kxl` | 128K | 2 + n-gram | Q4 | 52.8; 38.7 (half its experts in RAM) | – |
| legion | `3.8_27b-iq2xs` | 128K | n-gram | Q4 | –; 30.7 | 90.8 % |
| legion | `3.8_27b-q2kxl` | 64K | 2 + n-gram | Q4 | 85.5; 80.9 (max-power, Dynamic Boost; HDMI off) | 93.5 % |
| legion | `4_35b-q4kxl` | 128K | 2 + n-gram | Q4 | 74.8; 70.4 (experts in RAM, 6 GiB GPU cache; HDMI connected) | – |
| legtop | `3.8_27b-q6` | 128K | 2 + n-gram | Q4 | 45.9; 34.0 | 99.0 % |
| legtop | `4_35b-q4kxl` | 128K | 2 + n-gram | Q4 | 93.3; 85.2 (HDMI connected) | – |
| legtop | `flash-iq4` | 192K | 5 | Q8 | 24.9; 25.0 | 89.6 % (unsloth, against BF16) |
| deck | `3.5_4b` | 128K | 6 | Q8 | 27.2; 22.7 | – |
| deck | `3.5_9b` | 128K | 6 | Q8 | 17.2; 15.2 | – |
| deck | `3.8_27b-q2kxl` | 64K | 2 | Q4 | –; 6.5 | 93.5 % |
| deck | `3.8_27b-iq2xs` | 128K | n-gram | Q4 | –; 4.7 (edits 5.0) | 90.8 % |
| macbook | `3.5_4b` | 64K | – | Q8 | –; 3.6 with 4K (GPU) | – |

MTP depths are unsloth's: 2 for Qwen4-35B-A3B (measured by them) and for the 27B (their general
starting point), 5 for Flash-Next and 6 for Qwen3.5 4B/9B (their commands). Every changed preset was
re-measured on 2026-12-04 (b12973) and passed; at the 27B's previous depths the same runs were faster
(legtop `q6` 48.8 with 8K at MTP4, desktop `iq3xxs` 107.3 and `q3kxl` 54.1 at MTP4, Legion `q2kxl`
108.5 at MTP3, Deck 4B 25.6 and 9B 16.8 at MTP2); Flash is the same at MTP6 (25.1): [the December 4 report](../../docs/llm-trials/QWEN4_2026_12_04.md).

`4_35b` is Qwen4-35B-A3B (MoE, 3B active; `unsloth/Qwen4-35B-A3B-GGUF`, UD-Q4_K_XL): two files, the
second only its 10.7 GiB n-gram embedding table, which stays in the desktop's RAM (read from disk on
demand). It holds 128K with a Q4 cache on both GPUs with Legion's HDMI connected, and keeps 66–69 tok/s
with 64K–120K in context. Pi's thinking levels are translated to its template's (medium → high,
minimal → low). llama.cpp b12973 does not enforce a forced `tool_choice` for it; with `auto`, as Pi
sends, it called the tools every time.

The same file also runs on one machine, as `4_35b-q4kxl-128k` on the desktop or on Legion: the
experts of its first layers stay in RAM (`cpu_moe_layers`, llama.cpp's `--n-cpu-moe`), as many as the
GPU's VRAM reserve allows: 23 of 41 layers on the desktop. Legion keeps all of them in RAM and gives its
GPU to a 6 GiB cache of the most used ones (`moe_cache_mib`, `--moe-cache-mib`): 70.4 tok/s with 8K
instead of 58.1 with 30 layers in RAM. On the desktop's Vulkan GPU the same cache was slower (24 tok/s).
With 64K and 120K in context the desktop keeps 46–49 tok/s and Legion 49–68, but reading a long prompt
is slower than on legtop: 248 tok/s on the desktop and 512 on Legion at 120K (about 8 and 4 minutes for
a full context). A smaller file does not help the desktop much: UD-Q3_K_XL (16 layers in RAM) gave
49.5; 50.8 tok/s, still far from the 27B IQ3_XXS.

The last column is how often a 27B file picks the same most likely next token as unsloth's
Q8_0 (`llama-perplexity --kl-divergence`, 8 × 8,192 tokens of this repository's code and docs
and llama.cpp's server sources, Q8 cache, 2026-12-01; mean KLD: q6 0.0015, q3kxl 0.020,
iq3xxs 0.045, q2kxl 0.051, iq2xs 0.107). A different token is often an equally good one, but
the differences add up over long answers. Flash's figure is unsloth's, against its BF16 model.

Every model comes from unsloth. `3.8_27b` is Qwen3.8-27B (dense, `unsloth/Qwen3.8-27B-GGUF`):
`iq3xxs`, `q3kxl`, `iq2xs`, `q2kxl` and `q6` are its UD-IQ3_XXS, UD-Q3_K_XL, UD-IQ2_XS,
UD-Q2_K_XL and UD-Q6_K files. The 27B presets run entirely on the GPU. Legion's 64K one just fits
(about 390 MiB of its 12 GiB left) with its HDMI unplugged: plugged in, the NVIDIA card also
draws that screen and the preset refuses to start (insufficient free VRAM). While Legion serves
a model on mains power it switches to max-power and back, and `nvidia-powerd` (Dynamic Boost,
enabled at boot) lets its GPU draw up to 140 W instead of 70 W: twice the speed of the November
preset, which kept 10 FFN layers on the CPU ([the December 1 report](../../docs/llm-trials/LEGION_POWER_2026_12_01.md)). `flash` is Qwen3.8-Flash-Next (MoE): `flash-iq4` is its IQ4_XS file, on both machines
(legtop) only: the standalone Flash presets (desktop `flash-q2`, Legion `flash-iq1`) and legtop's
`flash-q4` were removed on 2026-12-01; the engine still builds standalone Flash commands. `3.5_4b` and `3.5_9b` are Qwen3.5 4B and 9B
(dense, Q4_K_M); on the Deck, the MTP builds (`unsloth/Qwen3.5-*-MTP-GGUF`).

The 27B choices trade quality (KL divergence from Q8_0) for context and speed: a Q4 KV
cache costs far less than a smaller weight quant, so the long presets keep the larger
weights and quantize the cache. Unsloth's IQ1/IQ2 files have no MTP head, so Legion's
128K preset drafts only with n-gram lookup. N-gram drafting (`ngram-mod`) proposes tokens copied
from the context: it needs no memory, changes no output, and speeds up edits and re-quoted
code (new code: unchanged). It is off on the Deck (with MTP its Vulkan driver produced
garbage) and on the MacBook (slower there). Coding tok/s is the mean of the first code and edit
answers. Measurements:
[the November 30 report](../../docs/llm-trials/UNSLOTH_2026_11_30.md), section "Afternoon: CPU layers
and n-gram drafting".

The Deck and the MacBook are slower by nature, and below the 10 tok/s floor of the
others where noted; they passed the same coding, shell, tool-call and cache checks.
The MacBook runs on its Iris Plus 640 (Vulkan, Mesa's ANV): prefill ~15 tok/s against
~9 on its two cores, so a fresh Pi session's first message still takes minutes; follow-ups
reuse the cache. The Deck's GPU may borrow up to 12 GiB of RAM (`config/deck/ttm-gpu-memory.conf`;
the kernel default is half of RAM), which fits the 9B's Q8 cache and the 27B at 128K; the
27B (unsloth's UD-IQ2_XS, the 128K Legion file) is the smartest and slowest Deck option. Measurements and rejected models (Inkling 2
Mini, Gemma 4 E4B, Spark-X2.6-4B): [the small-machine report](../../docs/llm-trials/SMALL_HOSTS_2026_11_29.md).

Speeds are harmonic means of decode speed over short coding/edit conversations,
with the whole context allocated but mostly empty: a filled window is slower.
Each preset passed coding, shell, tool-call and
prefix-cache checks and the 10 tok/s floor. Each context has its own measured
placement and MTP; smaller windows can be faster. Only passing sizes are listed;
retired models stay on disk. Details and rejected settings:
[the rollout report](../../docs/llm-trials/ROLLOUT_2026_11_07.md); memory per preset:
[memory observations](../../docs/llm-trials/MEMORY_PROFILES_2026_11_07.md).

## Memory headroom

A preset must leave this free after warm-up, so the desktop's apps keep running
(nothing is killed, and later app growth is not reserved against):

- standalone: 896 MiB VRAM (256 MiB on Legion, whose GPU draws no screen once its HDMI
  is unplugged) and 3 GiB available RAM per host;
- the Deck and the MacBook share one memory between CPU and GPU, so only RAM is
  checked, with smaller reserves set by the user: 1 GiB on the Deck (its 27B Q2_K_XL at 64K
  leaves 1.06 GiB), 1 GiB on the
  MacBook (8 GB);
- legtop `3.8_27b-q6`, `4_35b-q4kxl` and `flash-iq4`: 768 MiB VRAM on desktop, 256 MiB on Legion, 3 GiB
  RAM on both; Flash presets also budget prefill workspace at startup;

Flash's routed experts and the lazily fetched token embeddings live in VRAM, RAM
and NVMe-backed pages: "available RAM" includes reclaimable weight cache, so other
apps can evict it and cause SSD reads. The largest retained legtop IQ4_XS preset
is 192K (a filled 256K fell below the RAM reserve).

## Engine, files and caching

- Flash-Next: Daniel Han's `qwen4exp/mtp` llama.cpp revision
  `6fcaa16f4b360649933a54d1f91ad40ed35c0e11` plus this repository's RPC stage patch
  (`stage_rpc/`, wire protocol 78, LZ4 compression of stage packets: +21% code
  decode in its short legtop Q4 test, [report](../../docs/llm-trials/STAGE_RPC_LOSSLESS_TRANSPORT.md)).
  Shared Q4_K_M MTP, Q8 main KV, one slot, two recurrent context checkpoints. The
  AMD high-performance power policy is set while it runs and restored after.
- 27B and Qwen4: upstream llama.cpp b12973 (`59b716523f1ba73be12a9f0f51eb4c072b7fa523`, 2026-12-03, the
  first builds with Qwen4); every preset on it was re-measured on 2026-12-04 (8K in context). On
  the desktop it is faster again than b12868 (`iq3xxs` at MTP4: 107 against 78 tok/s).
- Deck and MacBook: upstream llama.cpp v1.1.0 (`074f1f3f730c1d17f34645d62c1859c74bedbdd8`),
  pinned per host in `profiles.json` (`hosts.<host>.llama_revision`); Vulkan on both.
  The Deck drafts with the MTP head of unsloth's Qwen3.5 MTP builds; on the MacBook
  drafting was slower, so it doesn't.
- Files: Flash-Next GGUFs, download receipts and runtime under
  `/home/max/app/Local AI/flash-next`; 27B files under `/home/max/app/Local AI/llama.cpp/qwen3.8-27b`, Qwen4 under `qwen4-35b-a3b` beside it.
  Every file is pinned in `profiles.json` (Hugging Face revision, size and SHA-256) to
  the one that was measured, so an upstream re-upload changes nothing until it is
  measured and pinned.
  Shards are SHA-256 verified on the server host; the peer receives its tensors over
  RPC and caches them on disk across starts. Missing artifacts are built or
  downloaded at the next start (first start needs Internet); verified ones are reused.
  Pi's status line shows that work while it runs: "Building the llama.cpp engine: step
  111 of 536 (20 %)" (the compiler's full output goes to `llama.cpp/build-<backend>.log`)
  and "Downloading <file>: 42 % (1.1 of 2.6 GiB)". Choosing a model again meanwhile is
  refused with what the host is busy with and since when (`activity.json`).
- Caching: a live conversation reuses its KV, recurrent and MTP state, and context
  checkpoints allow editing near the end of a prefix. The global slot RAM pool is
  off (`--cache-ram 0`) to spare app RAM. Switching or stopping a model discards
  live KV; Pi's saved history is simply reprocessed.

## Hosts, network and services

Desktop is `10.42.0.1`, Legion `10.42.0.2`, both as `max` over SSH; legtop uses RPC
port 50053 (the 27B RPC 50052). A switch only needs the hosts of the old and new
preset. It waits for running generations, locks those hosts, and stops its own
services; an unmanaged process on a needed port is refused, never killed. A failed
start cleans up and leaves Pi's configuration unchanged.

Services: `x86-64-setup-llm-server`, `x86-64-setup-llm-rpc`, and
`x86-64-setup-llm-tunnel` (keeps port 8080 local when the server is the other host).
The server registers every preset as the model ID `qwen-desktop-legion`. State and
logs are under `/home/max/app/Local AI`.

Before loading on Legion, the launcher gives its GPU up to 60 s to reach runtime
idle under the existing power policy, then continues anyway. Flash startup warms a
full prefill batch before checking the reserves.

### After wiping the machines

Each machine alone (`desktop-…`, `legion-…`, `deck-…`, `macbook-…` presets) needs
nothing more than its host configuration. For legtop, once per machine:

1. Direct link: the build writes it (`llm_direct_link` in
   `config/host/desktop.toml` and `legion.toml`, the cable's interface and
   address); check it with `nmcli connection show llm-direct`.

2. SSH: `sudo systemctl enable --now sshd`. If `/home/max/.ssh/id_mldsa44_ed25519` is
   missing, create it (`ssh-keygen -t mldsa44-ed25519 -f /home/max/.ssh/id_mldsa44_ed25519`;
   never replace an existing key; ML-DSA because Ed25519 alone is likely weakened).
   Run `ssh-copy-id -i /home/max/.ssh/id_mldsa44_ed25519.pub max@10.42.0.2` from
   desktop and the reverse from Legion, checking the fingerprint against
   `ssh-keygen -lf /var/lib/x86-64-setup-ssh/ssh_host_mldsa44_ed25519_key.pub` on the other machine. After a
   wipe, remove only the peer's old known-hosts entry, once its new fingerprint is
   verified.
3. Check: `ssh -o BatchMode=yes max@10.42.0.2 hostnamectl --static` from desktop, and
   the reverse.

## Installation and tests

Machine setup installs the controller and its assets under
`/usr/local/lib/x86-64-setup-llm` (`step/na_setup_app_wrappers.py`).

```sh
python3 -m unittest discover -s tests -p test_llm.py -v
```

Measurement reports are in [`docs/llm-trials/`](../../docs/llm-trials/), among them
[tuning](../../docs/llm-trials/TUNING_2026_11_05.md),
[occupied XL 100K](../../docs/llm-trials/XL_100K_TRIAL.md),
[light occupancy at 100K](../../docs/llm-trials/100K_LIGHT_TRIAL.md) and
[CPU weight residency](../../docs/llm-trials/XL_RESIDENCY_TRIAL.md). The MTP sweep
and tuning queue that produced the presets were removed on 2026-11-29 (git history
has them).
