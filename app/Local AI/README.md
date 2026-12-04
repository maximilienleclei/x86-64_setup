# Local inference on every machine

Each machine runs its own local model and serves only itself:

- the desktop (AMD RX 7800 XT) and Legion (RTX 5070 Ti Laptop) run Qwen4-35B-A3B on
  [Strata](https://github.com/Niko1221/Strata), an engine for mixture-of-experts models whose
  experts do not all fit in VRAM;
- the Deck (APU) and the MacBook (Iris Plus) run Qwen3.5 on llama.cpp.

You use them through Pi: selecting a preset in `/model` loads it, and closing the last Pi
session releases it ([Pi's README](../Pi/README.md)). The OpenAI-compatible API is at
`http://127.0.0.1:8080/v1` for the machine's own model.

Every machine also offers the desktop's and Legion's models: Pi on the desktop can use
Legion's `4_35b-q4kxl-320k`, Legion's Pi the desktop's `4_35b-q4kxl-128k`, and the Deck and the
MacBook both. The controller starts the model there over SSH (Tailscale, from anywhere) and
reaches it through a tunnel: Legion's model on `http://127.0.0.1:8081/v1`, the desktop's on
`http://127.0.0.1:8082/v1`. Sessions on different models run at the same time, each at its
machine's speed (measured side by side: 169 and 91 tok/s from the desktop, 151 and 91 from the
Deck). Two sessions on the same model share its single slot: one waits while the other answers.
Another machine's preset is listed only while Tailscale sees that machine online (Pi reads the
list when a session starts).

## The controller

`llm.py` is the engine behind Pi. There is no `llm` shell command; for diagnostics run it
directly (or `python3 "app/Local AI/llm.py"` from the checkout):

```sh
LLM=/usr/local/lib/x86-64-setup-llm/llm.py
python3 $LLM profiles                          # this machine's presets
python3 $LLM status                            # server, VRAM and RAM
python3 $LLM start 4_35b-q4kxl-320k --dry-run  # resolved settings, starts nothing
python3 $LLM start 4_35b-q4kxl-320k            # what Pi's /model does
python3 $LLM current                           # the presets reachable now: own, then the other machines'
python3 $LLM release                           # what Pi runs when its last session closes
python3 $LLM stop                              # stop this machine's model whoever uses it
python3 $LLM update                            # download, build or prepare everything ahead of time
```

## Presets

A preset name (`<model>-<context>k`) fixes the model, quantization, context and engine
settings together; it is the only way to choose them. Names are case insensitive and the
`k` suffix is optional. K is 1,024 tokens, shared by input and output.

| Machine | Preset | Engine | Context | Cache | Coding tok/s (empty; with 8K) |
| --- | --- | --- | --- | --- | --- |
| Legion | `4_35b-q4kxl-320k` | Strata | 320K | int8 | 177; 161 |
| desktop | `4_35b-q4kxl-128k` | Strata | 128K | int8 | 89; 96 |
| deck | `3.5_9b-128k` | llama.cpp | 128K | Q8 | 17.2; 15.2 |
| macbook | `3.5_4b-64k` | llama.cpp | 64K | Q8 | –; 3.6 with 4K (GPU) |

Coding tok/s is the mean of the first code and edit answers of the suite. With the same
engine at 128K, long contexts stay fast: 113–129 tok/s on Legion and 89 on the desktop with
about 119K in context, prompts read at about 2,000–2,600 tok/s.

`4_35b` is Qwen4-35B-A3B (MoE, 3B active, sparse attention), unsloth's UD-Q4_K_XL file: two
files, the second only its 10.7 GiB n-gram table. Strata keeps the most used experts in VRAM,
the others in RAM (computing some of them on the CPU there), and the context cache past the
most recent 16K tokens in RAM too; Qwen4's sparse attention reads only 2,048 earlier tokens
for each new one, so a long context costs little speed. Legion's 320K and the desktop's
128K are the most each keeps with its RAM and VRAM: on the desktop, 256K and 512K left too
little of both, and 512K ran at half speed (61; 48 tok/s). Pi's thinking levels are
translated to Qwen4's (medium → high, minimal → low, none → off), which Strata takes too.

`3.5_9b` (the Deck) and `3.5_4b` (the MacBook) are Qwen3.5 9B and 4B (dense, Q4_K_M); on the
Deck, unsloth's MTP build (`unsloth/Qwen3.5-9B-MTP-GGUF`) at MTP depth 6, unsloth's. The Deck's 4B
(27.2; 22.7 tok/s) was dropped: the 9B is the better coder at a usable speed. The MacBook runs on its
Iris Plus 640 (Vulkan, Mesa's ANV): prefill about 15 tok/s, so a fresh Pi session's first
message takes minutes; follow-ups reuse the cache. The Deck's GPU may borrow up to 12 GiB of
RAM (`config/deck/ttm-gpu-memory.conf`). Measurements and rejected models (Qwen4 IQ2_XXS,
Inkling 2 Mini, Gemma 4 E4B, ...): [the small-machine report](../../docs/llm-trials/SMALL_HOSTS_2026_11_29.md)
and [the December 4 report](../../docs/llm-trials/QWEN4_2026_12_04.md).

## Memory headroom

A start is refused, and the server stopped, unless after its first answer:

- Legion keeps 256 MiB of VRAM and 1 GiB of RAM free (freshly booted, its programs take 3.0 GB and
  about 1 GiB stays free at 320K);
- the desktop keeps 256 MiB of VRAM (its card also draws the desktop session) and 1 GiB
  of RAM free (its everyday use, mostly Brave, leaves 1.3-2 GB with the model loaded; swap
  is the cushion). Strata is told to leave 1 GiB of VRAM when it sizes its expert cache
  (`engine_vram_reserve_mib`): on this AMD card its prompt buffers then take 0.7–1.1 GiB of it;
- the Deck and the MacBook share one memory between CPU and GPU, so only RAM is checked:
  1 GiB free.

Nothing is killed, and later application growth is not reserved against.

## Engines, files and pinning

Everything is pinned in `profiles.json`:

- **Strata** (`"strata"`): a source checkout at the tested commit (its server and the scripts
  that derive its files from the GGUF), the Python packages of its server at fixed versions,
  and its prebuilt engine for each GPU make (0.1.74: `hip-rx7900` on the desktop,
  `cuda-cuda13` on Legion), checked by the SHA-256 of the engine's signed component file.
  The first start runs Strata's own setup once (`strata_engine.py`): it writes a 24 GB
  trunk view of the GGUF, an expert profile, the MTP drafter (built from Qwen's repository at
  a pinned revision) and the tokenizer, and installs the engine. The server runs with
  `--offline`; Strata's own update check never runs.
- **llama.cpp** on the Deck and the MacBook: v1.1.0 (`074f1f3f730c1d17f34645d62c1859c74bedbdd8`),
  built on first use (`engine_setup.py`); a rebuild keeps the new build and the one it replaced.
- **Models**: every GGUF pinned to its Hugging Face revision, size and SHA-256, downloaded
  with resume and checked before use.

Files live under `/home/max/app/Local AI`: `strata/` (checkout, `gguf/` with Qwen4's files
and what Strata derives from them, `data/`, `components/` with the engine), `llama.cpp/` on
the Deck and the MacBook, the server log, `active.json` and the download receipts in
`verified/`.

## Service and leases

`x86-64-setup-llm-server` runs the server under systemd (user), with its output in
`server.log`; `x86-64-setup-llm-peer-<machine>` is the SSH tunnel to another machine's server. A
model runs while someone holds a lease on it (`leases/`): `self` for this machine's Pi sessions,
or another machine's name. `release` drops this machine's lease, closes its tunnels and drops its
leases on the other machines; a model stops when its last lease goes. `stop` stops it regardless.
A machine that crashed while using another's model leaves its lease there: `stop` on the serving
machine clears it. A switch waits for a running generation, stops the previous server, and
refuses an unmanaged process on port 8080 (never killed). A failed start stops the server
and leaves Pi's configuration unchanged. While Legion serves a model on mains power it
switches to max-power and back: with `nvidia-powerd` (Dynamic Boost) its GPU may draw up
to 140 W instead of 70 W ([the December 1 report](../../docs/llm-trials/LEGION_POWER_2026_12_01.md)).
Before loading on Legion, the controller gives its GPU up to 60 s to reach runtime idle.

## Installation and tests

Machine setup installs the controller under `/usr/local/lib/x86-64-setup-llm`
(`step/na_setup_app_wrappers.py`).

```sh
python3 -m unittest tests.test_llm tests.test_llm_engine tests.test_llm_idle
```

Measurement reports are in [`docs/llm-trials/`](../../docs/llm-trials/); the newest is
[the December 4 report](../../docs/llm-trials/QWEN4_2026_12_04.md) (Qwen4, Strata, and the
end of legtop, Flash-Next and the 27B presets).
