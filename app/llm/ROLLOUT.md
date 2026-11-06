# Local inference rollout — November 2026

This rollout keeps `legtop` Q4_K_XL as the combined-machine default, with
IQ4_XS and the old 27B available. Both Flash-Next windows target the native
262,144-token limit, with 1 GiB VRAM and 3 GiB available RAM left per host.
The standalone Flash-Next preset is `flash-q2`: Q2_0, MTP3, 51,200 tokens.

## Combined-machine occupied context

XL completed a near-full check at **258,116 input tokens plus 8 generated
tokens**, in a 262,144-token allocation, without server errors. It reused
257,557 retained tokens after an earlier three-hour client timeout. The
gateway and probe timeout are now six hours. Cold processing at this window
can take hours; this is a capacity setting with a substantial speed cost.

The long test exposed workspace growth beyond startup: desktop's observed
free VRAM briefly fell to 163 MiB. The final defaults reduce desktop GPU
expert layers from 4 to **2 for XL**, and from 5 to **3 for XS**, freeing
additional VRAM for that workspace. Legion retains four GPU expert layers.
XL also moves expert layers 43–47 to desktop CPU; its worker RAM minimum
was about 4.1 GiB after this rebalance. Startup now warms a full 512-token
batch before checking the selected 1 GiB VRAM / 3 GiB available RAM reserve.

**Validation limits:** the near-full result used XL's earlier four-expert
desktop placement. The final more conservative placement is being applied
through the normal startup checks; the occupied test was not repeated. XS
passed native-window allocation/short generation earlier, but its native
occupied-window test remains unverified. Historical 100K tests used earlier
placements. Unverified aggressive smaller-context bands were removed;
smaller contexts now reuse the conservative placement. The user requested a
ten-minute cutoff, so further occupied-window and quant sweeps were stopped.

The old 27B Q6 option now defaults to its historical 94,208-token ceiling at
the user's request. The earlier 51,200-token default passed the new application
reserve; 94,208 has not been revalidated against that reserve. Startup still
enforces the configured headroom. `legtop` is the
combined-machine command name. Original standalone 27B defaults are retained.

## Standalone quant study

A mapped GGUF is not a guarantee of RAM residency. The lazy lookup table is
28.8 GB, and CPU computational weight pages can also be evicted to NVMe.
Consequently there is no useful "largest quant" based on successful mmap
alone. These presets choose practical throughput and verified tool/cache
behavior, with the requested application reserve. They do not claim that Q2
is fully resident in RAM plus VRAM.

Short, warmed desktop comparisons, all at a 51,200-token allocation:

| Target quant | GPU expert layers | Prose tok/s | Code tok/s | Local CPU weight mapping |
| --- | ---: | ---: | ---: | ---: |
| IQ1_S | 10 | 20.36 | 29.20 | 26.95 GB |
| IQ1_M | 10 | 23.35 | 30.38 | 27.89 GB |
| Q2_0 | 9 | 19.64 | 29.27 | 30.94 GB |
| IQ2_XS | 8 | 9.08 | 17.63 | 35.96 GB |

Q2 is the largest evaluated desktop quant near the earlier 20 tok/s target
on both short workloads. The next larger IQ2_XS imposed substantially more
CPU weight residency pressure and ran slower. This is a measured selection,
not a mathematical limit on disk-backed inference.

At 50,047 input tokens, desktop Q2 generated prose at **11.76 tok/s**.
Its cached full-context coding follow-up generated 643 tokens at
**20.74 tok/s**, produced complete Python, and passed its four generated
unit tests in a read-only, isolated network namespace. A final CACHE_OK
append reused 50,748 tokens and took **1.21 seconds**.

Desktop IQ1_S reached 99.99% CPU weight page residency after explicit
prefetch, then 97.81% after the occupied-50K coding/append workload. Its
occupied prose/code speeds were 15.98/25.08 tok/s. IQ1_M reached 97.91%
after prefetch before occupied-window validation. These are snapshots of
reclaimable Linux file cache, not pinned resident allocations or additional
RAM reserved for apps. All model sizes in GB here are decimal; hardware
reserves use binary GiB/MiB.

Legion's Q2 preset places four expert layers on its GPU, with attention,
shared paths and MTP also local. The remaining experts use its CPU and
NVMe-backed pages. The standalone server has no RPC endpoint or required
peer connection; its local engine and model receipts were checked through
the installed wrapper. Its filled-50K run completed without server errors: 4.48 tok/s prose and
7.05 tok/s cached code during the low-clock phase below. Those are not
post-recovery speed claims. A full-prefix append reused 50,100 tokens.

An experimental Legion IQ1_M run completed the 50K prompt and coding test,
but failed a cached-versus-cold tool-follow-up comparison. It is excluded
from the shipped presets. Q2 passed that comparison: **4.66 seconds cached
versus 108.78 seconds cold**, with identical expected replies.

## GPU clock recovery and benchmark comparability

Later runs observed NVIDIA SM clocks around 180–232 MHz and roughly 7 W,
with clock-event mask `0x400` (`reliability`). A separate CUDA workload
reported 100% GPU utilization while the clock stayed at 232 MHz. CPU clocks
were around 4.4–4.6 GHz, the AC adapter was online, and GPU temperature was
about 47–53 °C. An earlier short IQ1_M run reached 29.85/40.45 tok/s for
prose/code, while a later repeat reached 9.82/13.86 even with negligible SSD
reads for the code case. Paging alone does not explain that difference.

NVIDIA describes the reliability bit as a clock-limiting policy; it does
not identify the underlying cause. [NVML clock-event reference](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlClocksEventReasons.html).

Temporary stock clock, persistence, laptop performance-mode and supported
Dynamic Boost controller tests did not remove the limit. They were
restored, including the original CPU frequency ceilings. The power
controller remains disabled/inactive, persistence disabled, GPU clock
requests reset, and the laptop's original `balanced` profile restored.
The compositor holds a GPU context; the graphics session and apps stayed
running. Kernel logs also contain SBIOS platform-mode/target-temperature
query errors from boot; their relationship to the limit is unproven.

A later normal idle cycle succeeded: with only the managed test models
stopped, the existing automatic PCI runtime policy reported the GPU
**suspended**. After that idle period, the same CUDA workload reached about
**2.4 GHz and 70 W** and completed successfully. The compositor and apps
stayed open; power policy was not changed. The launcher now allows up to
60 seconds for that natural idle transition before Legion model loads, and
continues if apps keep it active. The reliability flag alone is not a fault
diagnosis; it also appears during ordinary idle clock changes.

`llm status` displays NVIDIA clocks and active clock limits. The standalone
Legion figures above precede this recovery; a fresh exhaustive throughput
comparison was deferred at the test cutoff. IQ2_XS and Q2_K_XL candidates
were downloaded and SHA-256 verified on Legion but remain unbenchmarked.
Q2_0 is the verified practical preset, not a proven absolute quant maximum.

The subsequent [clock investigation](LEGION_CLOCK_INVESTIGATION.md) did not
reproduce the persistent 232 MHz lock. Bounded tests reached 1.6–2.5 GHz at
46–54°C, with power-cap flags and conflicting software thermal counters.
The root cause remains unresolved; matching boot assertions alone are not
evidence that firmware caused the slowdown.

## Pi, provider choice and caching

```sh
llm start legtop
pi                                  # local, default
pi --set-anthropic-key               # hidden prompt, once on this host
pi --anthropic                      # native Anthropic SDK, Sonnet default
pi --anthropic --model opus
pi --providers
llm start desktop --model flash-q2
llm start legion --model flash-q2
```

The API key lives in a private host file, not Pi's model config, command
arguments or model subprocess environment. Per-session capabilities gate
cloud calls. The sandbox hides the new key store and other sessions'
capability records from ordinary file tools. The gateway fixes the API
host, refuses redirects, forwards streaming/tool/usage responses and has no
automatic provider fallback. No real Anthropic key was supplied or paid API
request made; both installed SDK versions passed the isolated mock tool
round-trip tests.

Local caching reuses live KV/recurrent/MTP prefixes, including checkpoint
rewinds. The global slot RAM cache remains disabled. Server restarts and
model switches lose live KV; Pi's saved conversation history survives and
can be reprocessed. RPC's disk weight cache is separate.

The installed Legion Pi 1.0.2 launcher, gateway and native CUDA backend
passed an actual two-turn session: READY then CACHE_OK. The second turn
reused **6,357 tokens** and took **5.02 seconds**, compared with **213.27
seconds** cold. Desktop Pi 0.87.1 also passed the real two-turn cache test
against the 27B backend. Provider mock tests cover both installed SDKs,
streamed tools, errors, key/session handling and cached usage.

## Reproduction and artifacts

Runtime JSON and generated code live in `/home/max/app/llm/flash-next`.
Rollout logs and the serial validation drivers live in
`/home/max/app/llm/rollout`. Reports retain exact commands, source/binary
checksums, model paths, timings, usage, output and cache checks. The model
and engine revision pins are in [README.md](README.md).

Useful logs include `single-desktop-q2-full.log`,
`single-desktop-q2-followups.log`, `legion-production-suite-q2.log`,
`legion-powerd-trial.log`, and `native-validation.log`. The model-family
selection remains explicit; no cloud calls or lower-quant fallback are
triggered by a local startup failure.

Final checks: 44 LLM tests, 14 Pi launcher tests and 12 provider tests passed.
