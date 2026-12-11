# macbook

MacBook Pro, i5-7360U (2 cores), Iris Plus 640, 2560x1600. `retroarch_level = 13`
with `retroarch_exclude = ["melondsds", "flycast"]`: the 2D systems, PS1, arcade, N64
and PSP. Its own lighter looks (`config/host/macbook/retroarch/`): the Philips CRT on
crt-guest-advanced's fastest version (the full one 47 fps, the fast one 58), the
Mark III and the Mega Drive on that CRT instead of the composite NTSC one (43–45),
the Game Boy Color's `authentic_gbc_fast` (the full one 33).

## Results (uncapped, native resolution, its own looks)

2026-12-09, one game per platform: Super Famicom 294, Game Boy Color 278, Mark III
192, Mega Drive 142, Game Boy 76.

2026-12-10:

| Platform | Game | fps |
| --- | --- | --- |
| PS1 | Silent Hill | 79 |
| PS1 | Ape Escape | 81 |
| PS1 | Tomb Raider | 79 |
| Super Famicom | Super Mario World 2: Yoshi's Island | 250 |
| Super Famicom | Super Mario RPG | 204 |
| N64 | Super Mario 64 | 203 |
| N64 | Donkey Kong 64 | 126 |
| PSP | Monster Hunter Portable 3rd | 498 |
| PSP | Kingdom Hearts: Birth by Sleep | 785 |
| GameCube | Metroid Prime | 60.4 |
| GameCube | F-Zero GX | 58.6 |
| Dreamcast | Skies of Arcadia | not measured |

Skies of Arcadia starts by hand, but the measuring run fails every time.

**Arcade**, the desktop's 46 kept games (68 needed for Midway's 54.7 Hz boards, 51
for Star Wars, 75 for the rest):

| Game | fps |
| --- | --- |
| Daytona USA | 49 (misses) |
| Ridge Racer | 54 (misses) |
| Breakout | 55 (misses) |
| Virtua Fighter | 68 (misses) |
| Star Wars | 74 (holds: needs 51) |
| Rampage | 80 |
| Soul Calibur | 83.5 |
| Asteroids | 89 |
| Tekken | 106 |
| Pong | 129 |
| the others | 123–388 |

## Decisions

- **The N64 and the PSP come here** (commit 887994e).
- The GameCube stays off (about 60 uncapped: no margin), the Dreamcast too: Flycast
  (`flycast` excluded, so a copy of the buildbot's core in the app home, 2026-12-10) shows Skies of
  Arcadia's loading at 25 fps, then stops itself about 30 s in (a `DEBUGBREAK!` assertion in its
  `shell/libretro/libretro.cpp`, SIGILL from its `ud2`) on this Intel GPU, and the DS stays with the Deck, as on the other
  Linux PCs.
- No arcade games here yet (only the desktop keeps them); when they come, Daytona
  USA, Ridge Racer, Breakout and Virtua Fighter are under the margin.
