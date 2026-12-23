# Local inference on every machine

Each machine runs its own local model and serves only itself, and the desktop and Legion together run one
that neither could hold ([DeepSeek-V4.1-Flash](#deepseek-v41-flash-on-two-machines)):

- the desktop (AMD RX 7800 XT) and Legion (RTX 5070 Ti Laptop) run Qwen4-35B-A3B on engines for
  mixture-of-experts models whose experts do not all fit in VRAM: the desktop on
  [Strata](https://github.com/Niko1221/Strata), Legion on [Basalt](https://github.com/jesdga95/basalt),
  Strata's fork for NVIDIA Blackwell cards;
- the Deck (APU) and the MacBook (Iris Plus) run Qwen3.5 on llama.cpp.

You use them through Pi: selecting a preset in `/model` loads it, and closing the last Pi
session releases it ([Pi's README](../../app/Pi/README.md)). The OpenAI-compatible API is at
`http://127.0.0.1:8080/v1` for the machine's own model.

Every machine also offers the desktop's and Legion's models: Pi on the desktop can use
Legion's `Qwen4-35B-A3B,NVFP4.basalt,768k`, Legion's Pi the desktop's `Qwen4-35B-A3B,UD-Q4_K_XL,128k`, and the Deck and the
MacBook both. The controller starts the model there over SSH (Tailscale, from anywhere) and
reaches it through a tunnel: Legion's model on `http://127.0.0.1:8081/v1`, the desktop's on
`http://127.0.0.1:8082/v1`. Sessions on different models run at the same time, each at its
machine's speed (measured side by side with Strata on both: 169 and 91 tok/s from the desktop,
151 and 91 from the Deck). Two sessions on the same model share its single slot: one waits while the other answers.
Another machine's preset is listed only while Tailscale sees that machine online (Pi reads the
list when a session starts). That machine names its presets itself (`profiles --json --own` over
SSH), so a machine whose image is older or newer still offers the right names; its answer is kept a
minute in `peer-<machine>-presets.json`, and when it can't be asked this machine's own copy of its
presets is used.

## The controller

`llm.py` is the engine behind Pi. There is no `llm` shell command; for diagnostics run it
directly (or `python3 "config/app/LLM Serve/llm.py"` from the checkout):

```sh
LLM=/usr/local/lib/x86-64-setup-llm/llm.py
python3 $LLM profiles                          # this machine's presets
python3 $LLM status                            # server, VRAM and RAM
python3 $LLM start Qwen4-35B-A3B,NVFP4.basalt,768k --dry-run  # resolved settings, starts nothing
python3 $LLM start Qwen4-35B-A3B,NVFP4.basalt,768k            # what Pi's /model does
python3 $LLM current                           # the presets reachable now: own, then the other machines'
python3 $LLM release                           # what Pi runs when its last session closes
python3 $LLM stop                              # stop this machine's model whoever uses it
python3 $LLM update                            # download, build or prepare everything ahead of time
```

## Presets

A preset name (`<model>,<quantization>,<context>k`, the first two as the model's file spells them) fixes the model, quantization, context and engine
settings together; it is the only way to choose them. Names are case insensitive and the
`k` suffix is optional. K is 1,024 tokens, shared by input and output.

| Machine | Preset | Engine | Context | Cache | Coding tok/s (empty; with 8K) |
| --- | --- | --- | --- | --- | --- |
| Legion | `Qwen4-35B-A3B,NVFP4.basalt,768k` | Basalt | 768K | int8 | 276; 245 |
| Legion + desktop | `DeepSeek-V4.1-Flash-1214,UD-Q2_K_XL,1024k` | Strata, split | 1M | FP4 | 15-16 (with 120K in use: 11) |
| Legion + desktop | `DeepSeek-V4.1-Flash-1214,UD-IQ2_XXS,1024k` | Strata, split | 1M | FP4 | 18-19 |
| desktop | `Qwen4-35B-A3B,UD-Q4_K_XL,128k` | Strata | 128K | int8 | 131; 152 (code; edit) |
| desktop | `Qwen4-35B-A3B,UD-Q4_K_XL,256k` | Strata | 256K | int8 | 126; 147 (code; edit; with 250K in use: 77) |
| deck | `Qwen3.5-9B,Q4_K_M,128k` | llama.cpp | 128K | Q8 | 17.2; 15.2 |
| macbook | `Qwen3.5-4B,Q4_K_M,64k` | llama.cpp | 64K | Q8 | –; 3.6 with 4K (GPU) |

Coding tok/s is the mean of the first code and edit answers of the suite. Long contexts stay
fast: 235 tok/s on Legion with about 120K in context (prompts read at about 4,500 tok/s), and
77 on the desktop with 250K (prompts at about 2,250 tok/s).

Qwen4-35B-A3B is a MoE (3B active, sparse attention). The desktop's `UD-Q4_K_XL` is
unsloth's: two files, the second only its 10.7 GiB n-gram table. Legion's
`NVFP4.basalt` is Basalt's own file (one 46 GB `.basalt`: NVFP4 experts, the n-gram table in Q8_0,
read from the SSD), closer to Qwen's full model (mean KLD 0.023 against 0.038). Both engines
keep the most used experts in VRAM, the others in RAM (computing some of them on the CPU
there), and most of the context cache in RAM too: both past the newest tokens (`kv_resident`), Strata 16K, Basalt
past the newest 20K (`kv_resident`). Qwen4's sparse attention reads only 2,048 earlier tokens
for each new one, so a long context costs little speed. On the desktop, 256K costs
1.3 GB of RAM more than 128K (so 128K is better with a browser open) and no speed; 512K made it swap. On Legion, Basalt kept its speed up to
896K (152 tok/s with 876K in context) and lost a third of it at 928K; 768K leaves margin
([the Basalt report](../../../doc/llm-trials/BASALT_2026_12_04.md)). Pi's thinking levels are
translated to Qwen4's (medium → high, minimal → low, none → off), which both engines take.

Qwen3.5-9B (the Deck) and Qwen3.5-4B (the MacBook) are dense models; on the
Deck, unsloth's MTP build (`unsloth/Qwen3.5-9B-MTP-GGUF`) at MTP depth 6, unsloth's. The Deck's 4B
(27.2; 22.7 tok/s) was dropped: the 9B is the better coder at a usable speed. The MacBook runs on its
Iris Plus 640 (Vulkan, Mesa's ANV): prefill about 15 tok/s, so a fresh Pi session's first
message takes minutes; follow-ups reuse the cache. The Deck's GPU may borrow up to 12 GiB of
RAM (`config/host/deck/ttm-gpu-memory.conf`). Measurements and rejected models (Qwen4 IQ2_XXS,
Inkling 2 Mini, Gemma 4 E4B, ...): [the small-machine report](../../../doc/llm-trials/SMALL_HOSTS_2026_11_29.md)
and [the December 4 report](../../../doc/llm-trials/QWEN4_2026_12_04.md).

## DeepSeek-V4.1-Flash on two machines

DeepSeek-V4.1-Flash-1214 has 748B parameters, 552B of them in the model and 196B in an n-gram
table that stays on the SSD. The weights of its GGUF (unsloth's UD-Q2_K_XL) take 200 GB; the two machines
have about 60 GB of VRAM and RAM for them. So:

- **Legion** runs the server, layers 20-39, the output and DeepSeek's DSpark drafter; **the desktop** the
  token embeddings, the n-gram table and layers 0-19. A step crosses the cable once each way: token ids
  there, the state after layer 19 back (80 KB a token). Layer 20 is where the model starts a new shared
  context cache, so neither half needs anything else from the other.
- **Experts live in three tiers** on each machine: VRAM (the ones in use now), RAM (the next ones; what VRAM
  evicts is copied back), and the SSD, read with direct I/O. The engine can read from two SSDs at once, a
  checked copy of most of the worker's layers on a second one (`split.second_ssd`, for UD-Q2_K_XL; skipped when that
  would leave less than `keep_free_gib` there); the desktop has none since December 2026: its 1 TB SSD holds games
  (the copy gained about 4%). While a layer is computed, the experts the next three will probably need are loaded.
- **The machine that waits works for the other**: it computes a share of the experts outside VRAM, from its own
  RAM and SSD (a question and its answer take about 0.3 ms of cable). So both have the files of every layer. Prompts of up
  to 2,048 tokens are read the same way, each layer's experts by both machines at once; in longer ones Legion mostly waits.
- The drafter only changes the speed, never the answer: the model checks every draft.

| | UD-Q2_K_XL | UD-IQ2_XXS |
| --- | ---: | ---: |
| unsloth's mean of 6 benchmarks (full model: 87.7) | 87.5 | 86.6 |
| Answers, tok/s, mean of six kinds (prose 13, JSON 22 with UD-IQ2_XXS) | 15-16 | 18-19 |
| A new prompt of 0.4K; 1.6K; 8K; 120K tokens | 5.4 s; 8 s; 16 s; 2 min 40 | 4-5 s; 6-7 s; 12 s; – |

UD-Q2_K_XL is the one to use: nearly the full model's answers. UD-IQ2_XXS answers about a fifth faster; to drop it, remove it from
`profiles.json` and `MODEL_NAMES` and delete its files (165 GB on each machine).
unsloth's scores were published before 1214, so most likely measured on 1017 (October's); none are out for 1214. A context of 1M tokens, the model's limit, costs about 1 GB of VRAM
over both machines and no measurable speed; filling it takes over 20 minutes.

Two departures from a plain run of those GGUFs: the n-gram table is UD-Q8_K_XL's (MXFP8, 203 GB; the engine
cannot read theirs, Q5_K), and of a long prompt only the last 128 tokens go through layers 21-39, as in DeepSeek's own
serving (logits: KL 0.005 to the full read, about what reading the prompt in other pieces changes).

It is Legion's preset: started anywhere, Legion's controller starts the desktop's half over SSH
(`x86-64-setup-llm-worker`, its log in `worker.log`), and stops it however its own half ends. Both
machines are taken: the desktop's own model is stopped first, and starting that one again gives DeepSeek
back (refused while another machine uses it). The cable must be plugged in. Both machines need the same
version of the engine. Both raise their clocks while it is loaded (`raise_clocks`: the GPUs get bursts of a
few ms, too short for their governors) and put them back after.

The first start downloads 208 GB on Legion and 402 GB on the desktop, builds the engine and copies 76 GB to
the second SSD; the next ones take about a minute. Images are not supported. How it was made and measured:
[the split report](../../../doc/llm-trials/SPLIT_DEEPSEEK_2026_12_15.md) and
[its third round](../../../doc/llm-trials/SPLIT_DEEPSEEK_2026_12_16.md).

## Memory headroom

A start is refused, and the server stopped, unless after its first answer:

- Legion keeps 256 MiB of VRAM and 1 GiB of RAM free. Basalt sizes its RAM copy of the
  experts to leave 1 GiB free itself (`engine_ram_reserve_mib`), so about 2 GB stays free at any
  context; while it serves, its guard parks or drops conversations before RAM runs short;
- the desktop keeps 256 MiB of VRAM (its card also draws the desktop session) and 1 GiB
  of RAM free (its everyday use, mostly Brave, leaves 1.3-2 GB with the model loaded; swap
  is the cushion). Strata is told to leave 1.5 GiB of VRAM when it sizes its expert cache
  (`engine_vram_reserve_mib`): on this AMD card its prompt buffers then take 0.7–1.1 GiB of it,
  and the desktop's own use varies (1 GiB left 241 MiB after warm-up one day: the load failed);
- the Deck and the MacBook share one memory between CPU and GPU, so only RAM is checked:
  1 GiB free;
- DeepSeek's two halves fill the memory free at the start with experts, less a reserve (`split` in
  `profiles.json`); part of that reserve the engine then uses. With too little free, the start is refused.

Nothing is killed, and later application growth is not reserved against.

**Legion makes room before it loads** (`make_room` in its preset). Basalt sizes its RAM copy of the
experts to the RAM free at load, and every GiB it cannot hold is read from the SSD while it generates:
on 2026-12-06, with 9.1 GiB free, it kept 1.8 GiB of experts in RAM, left 9.5 GiB on the SSD and ran at
38 tok/s instead of 236. So the controller, before loading:

- deletes your files of 1 MiB or more in `/tmp` (a tmpfs) that no process holds open and that nothing
  changed for 15 minutes, and prints each one: swap cannot free them (that day a Claude session's build
  archives, 4.5 GiB that zram could not compress);
- loads, and when Basalt reports experts on the SSD, stops it, swaps out your other processes
  (`memory.reclaim` of `user@1000.service`, no root; they keep running) for what it lacked plus 1 GiB,
  and loads once more (a load takes about 12 s). Only more than 1 GiB on the SSD counts: below
  that it costs a few percent at most (0.3 GiB: 216-229 tok/s); more still on the SSD after the
  second load is reported as a warning.

Its RAM copy is capped at 11 GiB (`resident_budget_gib`), just under the 11.1-11.3 GiB of experts the
GPU does not hold, so about 0.5 GiB of the coldest stay on the SSD. Without the cap, once they all fit,
Basalt lends their room to prompts and keeps none for its adaptive swaps ("the adaptive swaps have no
free place"): its GPU expert cache stops adapting, its hit rate falls from about 88% to 30%, and Legion
ran at 141 tok/s. With the cap: 233-244 (thinking off). Basalt refuses a cap above the RAM it finds
free ("--resident-budget-gib 11.0 too high: ...; max 10.8"); the controller then swaps out other
processes for the difference and loads again, and when it is still refused, loads without the cap:
Basalt then takes the RAM it finds free and cannot refuse, and the cap only matters when every expert
fits. A cap Basalt names is no safe second try: the processes swapped out take their RAM back within
seconds, so each load found less than the one before (on 2026-12-07 Basalt named 10.9, then refused it
for 7.4, and a start from the phone failed). Uncapped after a refusal: 10.4 GiB in RAM, 0.6 on the SSD,
232 tok/s (thinking off) and 161 (high). The 11 GiB copy needs about 28 GiB of Legion's 31 GiB available
before loading; that day, with Proton Drive holding 2.3 GiB, swapping reached 26.2.

Between two loads the controller also waits for the stopped server's RAM to come back (about 1.5 s on
Legion, up to 15 s).

## Engines, files and pinning

Everything is pinned in `profiles.json`:

- **Strata** (`"strata"`): a source checkout at the tested commit (its server and the scripts
  that derive its files from the GGUF), the Python packages of its server at fixed versions,
  and its prebuilt engine for the desktop's GPU (0.1.81, `hip-rx7900`), checked by the SHA-256
  of the engine's signed component file. Strata's setup installs the newest engine it finds;
  when that is another one, the pinned one is downloaded from its release (`install_engine`).
  The first start runs Strata's own setup once (`strata_engine.py`): it writes a 24 GB
  trunk view of the GGUF, an expert profile, the MTP drafter (built from Qwen's repository at
  a pinned revision) and the tokenizer, and installs the engine. The server runs with
  `--offline`; Strata's own update check never runs.
- **Basalt** (`"basalt"`) on Legion: a commit of its `main` (the model file needs 0.7.0, not
  yet released), built once per pinned commit with the `cuda` package (`basalt_engine.py`, about
  15 minutes; for Qwen4 only, `BASALT_MODELS=qwen4exp`), with its server's Python packages from
  that commit's `requirements.txt`. Each commit is built in its own folder; a receipt written
  last marks it complete, and the builds of other commits are removed. A start that needs a
  build stops the running model first: the build needs the RAM a loaded model holds.
- **The split engine** (`"split"`): Strata at the last commit with its DeepSeek engine, plus `split_engine.patch`,
  built once per version on both machines (`split_engine.py`; ROCm on the desktop, CUDA on Legion). The patch adds
  the two halves (`ds4_link.hpp`), the expert tiers and the shared work (`ds4_tiers.hpp`). Its guesses of the next
  layers' experts use corrections fitted to each quant, in `split/lookahead/<model>/` on each machine: not in this
  repository (64 MB each) and made by hand, with `DS4_XG_DUMP` and the patch's `tools/dsv41/fit_ahead.py`. Without
  them it guesses with the layers' own routers (measured 5 % slower, within the noise).
- **llama.cpp** on the Deck and the MacBook: v1.1.0 (`074f1f3f730c1d17f34645d62c1859c74bedbdd8`),
  built on first use (`engine_setup.py`); a rebuild keeps the new build and the one it replaced.
- **Models**: every file pinned to its Hugging Face revision, size and SHA-256, downloaded
  with resume and checked before use.

Files live under `/home/max/app/LLM Serve`: `strata/` on the desktop (checkout, `gguf/` with
Qwen4's files and what Strata derives from them, `data/`, `components/` with the engine),
`basalt/` on Legion (`models/`, one folder per built commit, the run config and `build.log`),
`split/` on the desktop and Legion (DeepSeek's `models/` and one folder per engine build),
`llama.cpp/` on the Deck and the MacBook, the server log, `active.json` and the download receipts in
`verified/`.

## The engine's sandbox

The engines are third-party native code (Strata's and Basalt's are small projects), and the model they
run can be anyone's. So the server runs in Bubblewrap (`sandboxed` in `llm.py`):

- **Its own network namespace, no route out.** Its port reaches the host only through
  `run/engine.sock`: a `socat` inside carries the socket's connections to the engine's `127.0.0.1:8080`, and
  one on the host listens on the host's `127.0.0.1:8080`, so `llm.py`, Pi's gateway and the other
  machines' SSH tunnels are unchanged. The engine can answer connections; it cannot open one.
- **No host sockets**: `/run` and `/tmp` are private (no D-Bus, so no `systemd-run` on the host, no Podman,
  no display, no agents). No nested user namespaces, no capabilities.
- **The GPU's device nodes only** (`/dev/dri`, `/dev/kfd`, `/dev/nvidia*`).
- **Files read-only.** This folder is writable only in a throwaway layer (in RAM, lost when the server
  stops), so nothing the engine writes reaches what `llm.py` later runs here on the host with network
  (Strata's setup, `pip`, Basalt's build). Its `~/.cache` is `engine-cache/`, which persists: compile caches,
  Basalt's log and conversation cache (`~/.cache/basalt`, hard-coded).

The desktop's half of DeepSeek runs in the same sandbox, without a port: the two halves talk through
`run/stage.sock`, which `socat` carries over the cable (the desktop's end listens on 10.42.0.1 and lets only
10.42.0.2 in).

Measured on 2026-12-06: same speed as without it on the desktop (Strata), Legion (Basalt) and the
Deck (llama.cpp). Preparing an engine (downloads, builds, Strata's setup) still runs on the host:
those are the pinned commits and files above.

## Service and leases

`x86-64-setup-llm-server` runs the server under systemd (user), with its output in
`server.log`; `x86-64-setup-llm-peer-<machine>` is the SSH tunnel to another machine's server. A
model runs while someone holds a lease on it (`leases/`): `self` for this machine's Pi sessions,
or another machine's name. `release` drops this machine's lease, closes its tunnels and drops its
leases on the other machines; a model stops when its last lease goes. `stop` stops it regardless.
Without a request for 30 minutes (`idle_stop_minutes` in `profiles.json`) the server stops by itself,
whoever holds a lease (`wait_until_unused`); the next message loads the model again.
A machine that crashed while using another's model leaves its lease there: that limit clears it,
or `stop` on the serving machine. A switch waits for a running generation, stops the previous server, and
refuses an unmanaged process on port 8080 (never killed). A failed start stops the server
and leaves Pi's configuration unchanged. While Legion serves a model on mains power it
switches to max-power and back: with `nvidia-powerd` (Dynamic Boost) its GPU may draw up
to 140 W instead of 70 W ([the December 1 report](../../../doc/llm-trials/LEGION_POWER_2026_12_01.md)).
Before loading on Legion, the controller gives its GPU up to 60 s to reach runtime idle.

## Installation and test

Machine setup installs the controller under `/usr/local/lib/x86-64-setup-llm`
(`build/na_setup_app_wrappers.py`).

```sh
python3 -m unittest test.test_llm test.test_llm_engine test.test_llm_idle test.test_llm_split
```

Measurement reports are in [`doc/llm-trials/`](../../../doc/llm-trials/); the newest are
[the desktop's](../../../doc/llm-trials/DESKTOP_STRATA_2026_12_16.md) (Strata 0.2.32 and its settings),
[the split report](../../../doc/llm-trials/SPLIT_DEEPSEEK_2026_12_15.md) and [its third round](../../../doc/llm-trials/SPLIT_DEEPSEEK_2026_12_16.md) (DeepSeek-V4.1-Flash on two machines),
[the Basalt report](../../../doc/llm-trials/BASALT_2026_12_04.md) (Basalt against Strata on
Legion, and how far its context goes) and [the December 4 report](../../../doc/llm-trials/QWEN4_2026_12_04.md)
(Qwen4, Strata, and the end of legtop, Flash-Next and the 27B presets).
