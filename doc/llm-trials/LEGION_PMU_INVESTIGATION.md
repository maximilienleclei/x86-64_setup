# Legion PMU halt — 2026-11-06

Performance testing was stopped for this investigation. The user authorized
the recovery reboot; no driver, firmware, power policy, clocks or BIOS settings
were changed. No diagnostic stress workload or deliberate crash reproduction
was run. All managed inference units were stopped afterward.

## Finding

The first recorded failure at 11:59:21 EST was NVIDIA Xid 62, with
`_kgspRpcGspEventPmuHalted: Received signal from GSP that PMU has halted`.
Xid 154 immediately requested PF FLR recovery. GPU operations subsequently
returned `NV_ERR_RESET_REQUIRED`; an idle wait did not restore CUDA.
The authorized reboot at 12:08 restored `cuInit(0)` successfully, and the
post-reboot NVIDIA query reports recovery action None.

This establishes a GPU microcontroller/driver failure, but does not identify
its underlying cause. A firmware/power-management problem is a working
hypothesis. A CUDA/backend workload triggering a driver fault and hardware
instability remain possible. The earlier persistent low-clock episode is
not established to have the same cause.

## Timeline and workload

* The preceding IQ4_XS 256K/MTP3 short suite completed successfully. Its 44
  one-second GPU samples, 11:57:01–11:57:44, measured 46–54°C and 7.65–27.05 W;
  none set the software/hardware thermal clock-event bits. These samples
  precede the crash and cannot establish the exact failure-time temperature.
* The next job began at approximately 11:57:45: IQ4_XS, 65,536 context,
  MTP4, six GPU expert layers on each machine, expert down layer 30 on CPU,
  and early CPU expert layer 0 assigned to Legion. The same placement had
  previously completed the short suite with MTP3; that is not a controlled
  MTP3/MTP4 crash comparison.
* The launcher observed natural runtime suspension after seven seconds.
  This was PCI runtime power management, not whole-system sleep. Model
  loading then completed sufficiently to enter the 512-token warm-up.
* At 11:59:21 PMU halt/Xid 62 preceded reset-required errors. The RPC worker
  aborted at 11:59:22. systemd reports 24G peak unit memory; no core was
  retained because resource limits disabled the dump.
* KWin channel removal at 11:59:51 and graphics MMU/IOMMU faults at 12:00:21
  followed the initial halt. Their order does not support treating them
  as the first observed fault.
* Subsequent MTP6/MTP8 launches encountered the already unavailable CUDA
  device. They are not independent crash reproductions or speed results.

The failed warm-up had no continuous GPU telemetry: the suite's sampler
started only after warm-up. Repeated launches also overwrote the worker's
original file log. Those gaps prevent stronger conclusions about the
specific CUDA operation, peak VRAM or exact power-state transition.

## Other checks

Legion runs NVIDIA open module/GSP/userspace 615.78.08, CUDA 13.4.3 and
CachyOS 7.3.1-1; the installed module vermagic matches that kernel.
Runtime D3 is enabled (fine-grained), PCI power policy auto, platform profile
balanced, default/current GPU ceiling 70 W. The NVIDIA report records
VBIOS 98.05.41.00.11. No forced clock or power changes were made here.

The three retained boot journals show one initial Xid 62 incident (followed
by its reset/channel-error cascade). No system suspend service entries
were found in the affected boot. There was no contemporaneous kernel OOM,
PCIe AER or thermal shutdown message. A separate global OOM killed an
older RPC trial worker at 20:19:27 on November 5; it must not be conflated
with this November 6 firmware halt.

## Upstream evidence and limits

[NVIDIA's Xid catalog](https://docs.nvidia.com/deploy/xid-errors/analyzing-xid-catalog.html)
classifies Xid 62 as an internal microcontroller halt and Xid 154 as the
associated recovery-action report. Its [triage guide](https://docs.nvidia.com/deploy/gpu-debug-guidelines/gpu-node-triage.html)
recommends collecting/reporting the issue and resetting the affected GPU.

[Issue 1307](https://github.com/NVIDIA/open-gpu-kernel-modules/issues/1307)
contains firsthand RTX 5070 and other Blackwell PMU-halt reports, including
idle failures. This laptop's raw payload is:

```
32519f73 00037788 00000000 206ff058 206f177a 206eec6c 20672cb8 206f4174
```

It differs from the prominent `0000ce28 ... 207381c0 ...` signature in
that issue. Similar error categories do not establish the same firmware
path or a verified fix. [Issue 1473](https://github.com/NVIDIA/open-gpu-kernel-modules/issues/1473)
reports related failures on the same driver version after system sleep,
which is not the observed context here. Neither report establishes that
MTP4, runtime D3, the compositor, or this kernel caused this incident.

## Before further experiments

The controller now has a CUDA child-process preflight (commit 617b8de),
tested against no-device and successful enumeration states. This catches
a dead CUDA device before stopping an existing profile; it does not cure
or prevent a firmware crash. It is committed in source; installed launchers
must receive the updated controller before relying on that check.

Future diagnostic runs should capture GPU telemetry during loading/warm-up,
preserve both server/worker logs on the first error, and stop affected-host
experiments immediately rather than attempting the remaining queue. Keep
stock power settings. Start any controlled diagnostic comparison with the
previously successful configuration and change one variable, with failure
capture active. No claim of crash prevention is justified yet. A driver
comparison would require a planned package change and reboot; none was
performed. Do not automatically reboot/reset a user's active graphics GPU.

## Local evidence

Private raw artifacts are in
`/home/max/app/llm/preset-tuning/driver-fault/`: previous/current kernel
journals, the onset system journal window, NVIDIA reports and module/power
configuration, plus `legion-pmu-investigation.log.gz` collected after
recovery using NVIDIA's safe mode. The latter cannot recreate volatile
firmware state from before reboot. Nothing was uploaded or sent to NVIDIA.
Benchmark JSONs and `queue2.log` remain in the parent tuning directory.
