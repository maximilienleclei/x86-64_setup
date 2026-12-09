# Legion: Q2_K_XL entirely on the GPU, Dynamic Boost and max-power — 2026-12-01

Question: can Legion's 64K preset (`3.8_27b-q2kxl-64k`: MTP3, Q4 cache, n-gram) run
without its 10 CPU FFN layers, and does the GPU's power setting matter?

Setup: Legion Pro 7 16AFR10H, RTX 5070 Ti Laptop (12,227 MiB), NVIDIA 620.73.04,
llama.cpp b12868 (`3e23348`), driven from the desktop over the cable, on mains.
Speeds are decode tok/s of the v5 suite's cases, first code / edit answers.

## GPU memory

The NVIDIA card has two screen outputs in use only with something plugged into its
HDMI port (the built-in screen is on the AMD Radeon 610M). With HDMI connected the card
had 307 MiB in use with no model; unplugged, 91 MiB (driver 77, KWin 10, Xorg 4).

All on the GPU, MTP3, HDMI unplugged, free VRAM after load and the first answers:

| Context | Free VRAM |
| --- | --- |
| 32K | ≥ 896 MiB (HDMI connected) |
| 40K | 881 MiB (HDMI connected) |
| 48K | 653 MiB (HDMI connected), about 870 unplugged |
| 64K | 410 MiB after load, 388 after three answers (HDMI unplugged) |

About 28 MiB per 1K tokens (main and MTP caches). On November 30 the same 64K did not
load (HDMI was connected then, and the engine was older). Legion's standalone reserve
became 256 MiB: its GPU draws no screen once HDMI is out, and legtop already used 256 MiB
there. With HDMI in, the preset is refused at start rather than failing later.

## Power

Without `nvidia-powerd` the card holds a 70 W limit whatever the platform profile
(balanced, performance and max-power all measured 55 / 66 at 69 W, 1,600 MHz); the
driver refuses `nvidia-smi -pl` on this laptop GPU. `nvidia-powerd` (installed with
nvidia-utils, disabled by default) enables Dynamic Boost, and the profile then matters
(64K, all on the GPU, same requests replayed from the November 30 report):

| Setting | Code | Edit | Shell | Tool | GPU power | Clock | Max temp |
| --- | --- | --- | --- | --- | --- | --- | --- |
| November preset (10 CPU layers), balanced, no Dynamic Boost | 37.8 | 44.9 | 36.4 | 38.0 | | | |
| All on GPU, any profile, no Dynamic Boost | 55.0 | 66.3 | 55.3 | 56.1 | 69 W | 1,600 MHz | 56 °C |
| All on GPU, Dynamic Boost, balanced | 66.6 | 81.4 | 66.9 | 70.7 | 91 W | 1,990 MHz | 55 °C |
| All on GPU, Dynamic Boost, max-power | 80.6 | 96.6 | 79.6 | 83.7 | 138 W | 2,440 MHz | 65 °C |

## Full v5 suite (adopted settings)

All on the GPU, Dynamic Boost, max-power, HDMI unplugged; every output, tool and
cache check passed with no correction:

| Tokens in context | Code | Edit | Shell | Tool | Mean task seconds |
| --- | --- | --- | --- | --- | --- |
| 0 | 77.6 | 106.9 | 78.0 | 84.0 | 6.26 |
| 8K | 115.8 | 119.8 | 79.6 | 142.7 | 4.93 |
| 32K | 72.5 | 80.2 | 61.2 | 69.6 | 6.51 |

Over the run: 136 W on average while busy (141 W at most), 2,390 MHz, 72 °C at most,
384 MiB of VRAM free at least. Report: `/home/max/app/Local AI/qualify/legion-q2kxl-64k-gpu-boost-20261201.json`.

## Adopted

- `nvidia-powerd` enabled at boot on Legion (`step/le_configure_legion_gpu.py`).
- `llm.py` sets Legion's platform profile to max-power while it serves a model (its
  server or its legtop RPC half) on mains, and puts the previous profile back when the
  model stops, unless it was changed meanwhile; a tmpfiles rule lets max write the profile.
- The 64K preset has no CPU layers; Legion's standalone VRAM reserve is 256 MiB.
- Not changed: the battery's conservation mode was already on (charge type Long_Life).
