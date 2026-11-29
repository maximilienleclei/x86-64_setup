# Memory observations by LLM preset — November 7, 2026

These are **whole-machine GPU usage** and **available system RAM while the
model was running**. GPU usage includes existing apps, as reported by AMD
sysfs/NVIDIA SMI; NVIDIA driver-reserved memory is not included in SMI's used
value. These are not clean model-only allocation measurements.

Available RAM includes reclaimable GGUF file-cache pages. It is not a
measurement of unused RAM, and subtracting it from total RAM does not give
the model's resident weight footprint. Exact model-only physical RAM usage
was not recorded consistently across all presets. In particular, process RSS
can include GPU mappings as well as mapped weight pages, so it is not used as
a substitute here.

Except XL, VRAM is the larger post-task reading from short and occupied checks;
RAM is the smallest sampled available amount in those checks. They need not
be simultaneous. Occupied checks use 2K for standalone Flash, 4K/8K for dense
models and 8K for combined Flash; these do not certify a filled window.
XL uses a later live snapshot of the restored, adjusted 100K placement.

All values below are **GiB**. For legtop, pairs are **Desktop / Legion**.
Each model's largest listed context is its default.

| Target | Model | Context | System VRAM in use | System RAM available | Measurement |
| --- | --- | ---: | ---: | ---: | --- |
| desktop | `27b-iq3xs` | 112K | 14.95 | 27.30 | short + occupied checks |
| desktop | `27b-iq3xs` | 84K | 13.95 | 27.08 | short + occupied checks |
| desktop | `27b-iq3xs` | 56K | 12.95 | 27.33 | short + occupied checks |
| desktop | `27b-iq3s` | 96K | 14.71 | 27.28 | short + occupied checks |
| desktop | `27b-iq3s` | 72K | 13.86 | 27.11 | short + occupied checks |
| desktop | `27b-iq3s` | 48K | 13.00 | 27.35 | short + occupied checks |
| desktop | `27b-iq4` | 56K | 15.10 | 27.30 | short + occupied checks |
| desktop | `27b-iq4` | 42K | 14.84 | 27.14 | short + occupied checks |
| desktop | `flash-q2` | 256K | 15.05 | 27.35 | short + occupied checks |
| desktop | `flash-q2` | 192K | 14.87 | 27.43 | short + occupied checks |
| desktop | `flash-q2` | 128K | 15.00 | 27.43 | short + occupied checks |
| desktop | `flash-iq2` | 50K | 14.62 | 27.44 | short + occupied checks |
| legion | `27b-iq3xxs` | 40K | 10.65 | 24.71 | short + occupied checks |
| legion | `27b-iq3xxs` | 30K | 10.63 | 24.79 | short + occupied checks |
| legion | `27b-iq3xs` | 32K | 10.63 | 25.07 | short + occupied checks |
| legion | `27b-iq3xs` | 24K | 10.66 | 24.95 | short + occupied checks |
| legion | `27b-iq3s` | 16K | 10.62 | 24.89 | short + occupied checks |
| legion | `27b-iq3s` | 12K | 10.64 | 24.85 | short + occupied checks |
| legion | `flash-iq1` | 96K | 10.56 | 24.67 | short + occupied checks |
| legion | `flash-iq1` | 64K | 10.67 | 24.79 | short + occupied checks |
| legion | `flash-iq1` | 50K | 10.51 | 24.63 | short + occupied checks |
| legtop | `27b-q6` | 92K | 14.90 / 10.67 | 27.06 / 25.25 | short + occupied checks |
| legtop | `27b-q6` | 69K | 13.87 / 11.07 | 27.04 / 25.26 | short + occupied checks |
| legtop | `27b-q6` | 46K | 13.42 / 10.59 | 27.05 / 25.24 | short + occupied checks |
| legtop | `flash-iq4` | 192K | 12.90 / 10.04 | 27.21 / 5.43 | short + occupied checks |
| legtop | `flash-iq4` | 128K | 15.09 / 9.98 | 27.27 / 4.83 | short + occupied checks |
| legtop | `flash-iq4` | 64K | 15.04 / 9.67 | 27.22 / 4.00 | short + occupied checks |
| legtop | `flash-q4` | 100K | 14.62 / 11.21 | 22.96 / 1.30 | live XL snapshot |

The model's **assigned** CPU weights can exceed currently resident pages when
mmap/NVMe paging is active. Flash-Next therefore uses RAM and storage even
when the available-RAM column looks large. For runtime values, use `llm status`.
See [the rollout report](ROLLOUT_2026_11_07.md) for speed qualification and headroom policies.

Sources: the per-context `validation.report_path` and `occupied_validation`
records in `profiles.json`, plus
`/home/max/app/Local AI/preset-tuning/xl-restoration-20261107/memory-for-profiles.json`
for the current XL snapshot.
