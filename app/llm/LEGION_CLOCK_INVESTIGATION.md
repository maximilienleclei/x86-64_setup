# Legion clock investigation — 2026-11-06

The earlier persistent 232 MHz limit did not reproduce during this follow-up.
Ordinary GPU-core overheating is unlikely to explain that event, but its
underlying cause remains unresolved. No permanent power or driver changes
were made.

## Current measurements

Legion Pro 7 16AFR10H / RTX 5070 Ti Laptop, BIOS SMCN20WW,
NVIDIA 615.78.08 open module, CachyOS kernel 7.3.1-1. Mains power was online;
battery was not discharging. The active combined XL server stayed loaded,
with its request slot idle before and after these checks. Apps stayed open.

Three bounded runs used the same existing CUDA diagnostic (256 KiB output,
400 kernel launches), each completing successfully in approximately 12 s.
This isolates GPU boost from model paging and Ethernet, but is not an LLM
throughput benchmark.

* Initial balanced run: boosted to 2,520 MHz, then mostly 1,605 MHz / 37.5 W.
  GPU temperature was 46–51°C under load.
* Temporary performance profile: again briefly 2,520 MHz, then mostly
  1,605 MHz / 37.5 W, 47–52°C. It did not eliminate the lower-clock periods.
* Balanced repeat: initially 1,605 MHz, then 1,950–2,017 MHz / about 70 W,
  reaching 54°C. The original balanced profile was restored and verified.

The active clock-event mask under load was `0x4` (software power cap),
rather than a sampled thermal event. The reported ceiling/default power
limit was 70 W. A lower instantaneous draw does not establish a faulty cap;
platform power control and changing performance states need further tracing.
The idle 180 MHz / roughly 3.3 W reading is not itself a slowdown.

## Thermal evidence and its limits

Current GPU temperature margin was 41–46°C below the operating limit at
the idle snapshots. NVIDIA's T.Limit reading is a **margin**, not an absolute
temperature. Fans were running. The hardware thermal-slowdown and external
power-brake duration counters remained zero. No new NVRM/Xid/thermal kernel
messages appeared during the tests.

However, the software thermal-duration counter exactly matched the power-cap
counter and increased by 11,500,098 microseconds across the first workload,
despite cool core readings and sampled power-cap-only flags. Both counters
stayed unchanged during a separate five-second idle interval. This is an
unresolved telemetry inconsistency, not proof of either overheating or a
driver bug. GPU memory and hottest-point temperatures are unavailable, so
all possible thermal causes cannot be excluded from these measurements.

## Driver and firmware evidence

The two SBIOS temperature/power-mode assertions occur at boot, not during
these tests. An upstream issue describes matching assertions as an
initialization-order problem with cosmetic boot messages; that is the
reporter's diagnosis on other hardware, not a verified fix for this laptop.
Those messages alone cannot explain the earlier clock lock.

The earlier same-workload recovery after a natural runtime-suspend cycle
still makes a driver/firmware/power-state problem a working hypothesis.
Neither that recovery nor today's clock changes identifies the trigger.
The existing launcher idle wait remains a mitigation, not a proven cure.
No driver update, GPU reset, system suspend or model restart was performed
in this follow-up.

If the severe limit recurs, collect simultaneous clock-event, temperature,
power, runtime-PM and kernel-log samples **before** restarting the model.
That is needed to establish whether the same policy is limiting a busy GPU
and what transition precedes it. Current tests do not revise the earlier
standalone Q2 token-per-second measurements.

## Evidence

## Evening inference comparison

After the PMU recovery reboot, a fresh bounded CUDA check again reached
2,565 MHz / 14,001 MHz memory at full utilization and completed without error.
Native Q2's mixed coding workload nevertheless measured 7.2–9.7 tok/s.
An identical coding request rose from 7.0 tok/s on its first run to 38.0 on
the next automatic-clock run. A temporary stock-range clock floor produced
45.4 tok/s, followed by 39.3 after automatic clocks were restored; the output
hash was identical in all four requests. Weight-cache and graph warm-up
effects need to be separated before attributing this difference.

The complete legtop coding/tool sequence showed much less benefit: 35.0 s
with the temporary floor versus 35.5 s on the following automatic-clock run.
The initial automatic run took 38.2 s and read 296 MiB from desktop's disk;
the later two read about 1 MiB and 0 MiB. This does not justify a permanent
clock-floor policy. Automatic clocks were restored, and the stock 70 W power
limit was not changed. The separately configured AC runtime keep-awake
policy remains in place.

These checks are recorded under `/home/max/app/llm/preset-tuning/` in
`clock-health-post-native.log`, `clock-inference-compare.log`, and
`clock-legtop-compare.json`.

## Earlier evidence

Raw scripts and output are under `/home/max/app/llm/rollout/`:
`legion-clock-investigation-current.{py,log}` and
`legion-clock-profile-compare.{py,log}`. Earlier paired evidence is in
`legion-cuda-boost-diagnostic.log` and `legion-natural-idle-cycle.log`.

References:

* [NVIDIA clock-event definitions](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlClocksEventReasons.html)
* [NVIDIA temperature and power reporting](https://docs.nvidia.com/deploy/nvidia-smi/index.html)
* [NVIDIA runtime power-management documentation for the installed driver](https://download.nvidia.com/XFree86/Linux-x86_64/615.78.08/README/dynamicpowermanagement.html)
* [Upstream report on matching boot assertions](https://github.com/NVIDIA/open-gpu-kernel-modules/issues/1360)
