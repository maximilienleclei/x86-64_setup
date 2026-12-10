# RetroArch speed trials on the PCs

Records of how fast each PC runs each RetroArch platform it takes, with the look
(shader preset) it uses there, and what was decided from them: which platforms a
host takes (`retroarch_level`, `retroarch_exclude` in `config/host/<host>/<host>.toml`)
and which presets it replaces (`config/host/<host>/retroarch/`). One file per PC:
[desktop](desktop.md), [legion](legion.md), [deck](deck.md), [macbook](macbook.md).
How a look is chosen is in `doc/RECIPES.md`, "Choose a platform's look in RetroArch".
The Android devices' measurements are in AArch64_setup (each device's file, and
`retroarch.md` for its methods).

## How a PC is measured

`bash config/app/RetroArch/measure_speed.sh <core> "<platform folder>/<game>" [<preset>]`
runs the game through RetroArch's launcher, fullscreen at the screen's native
resolution, with the PC's own presets in place, uncapped (`video_vsync` and
`audio_sync` off), once for 120 frames and once for 1920, and prints the rate the
difference gives: startup, loading and shader compiling are left out. Saves go to
the sandbox's private `/tmp`, so a run never writes one into the shared folder.

## What counts as full speed

No dips: a game must run at least **25% above its native rate** uncapped, so that a
scene heavier than the measured ones still holds. That is 75 fps for a 60 Hz game;
68 for Mortal Kombat and NBA Jam (Midway's boards run at 54.7 Hz); 51 for Star
Wars, which MAME runs at 41.0 Hz (12.096 MHz / 4096 / 12 / 6), so about 41 fps on
screen is its full speed.

## Caveats

- 1920 uncapped frames are only the first ~30 s of game time at 60 Hz: mostly
  intros, logos and menus, the PS2's BIOS screen. A system whose heavy scenes come
  later (3D games) can measure better than it plays; there the decision also weighs
  what is known of the emulator on that hardware (the Deck's PS2).
- RetroArch occasionally fails on exit, and the script then reports that the game
  "did not run to the end" (seen with Q*bert, Final Fight, Tetris, Skies of
  Arcadia): run it again, it succeeds.
