# deck

Steam Deck, Zen 2 4 cores, RDNA 2 APU, 1280x800. `retroarch_level = 16`: the 2D
systems, PS1, arcade, DS, N64, Dreamcast, PSP, GameCube/Wii, 3DS and PS2, nothing
excluded. Every shared preset holds (74 fps or more, 2026-12-09); its own files
(`config/host/deck/retroarch/`) are only the DS's and the 3DS's screen layouts for
its wide screen (DS: melonDS DS's hybrid layout; 3DS: Azahar's large screen).

## Results, 2026-12-10 (uncapped, native resolution)

| Platform | Game | fps |
| --- | --- | --- |
| N64 | Donkey Kong 64 | 105 |
| Dreamcast | Skies of Arcadia (its `.gdi`: its `.cue` files have no `FILE` lines) | 150 |
| GameCube | F-Zero GX | 329 |
| GameCube | Metroid Prime | 218 |
| Wii | Xenoblade Chronicles | 206 |
| Wii | Super Mario Galaxy | 225 |
| PSP | Monster Hunter Portable 3rd | 514 |
| PS2 | Shadow of the Colossus | 249 |
| PS2 | Final Fantasy X | 330 |
| PS2 | Katamari Damacy | 349 |
| Super Famicom | Super Mario World 2: Yoshi's Island | 418 |
| Super Famicom | Super Mario RPG | 405 |

Earlier, 2026-12-09: N64 317, Dreamcast 140, GameCube 225, Wii 126 (other games).

**Arcade**, the desktop's 46 kept games, run from its folder (68 needed for Midway's
54.7 Hz boards, 51 for Star Wars, 75 for the rest):

| Game | fps |
| --- | --- |
| Breakout | 62 (misses) |
| Daytona USA | 68 (just under) |
| Virtua Fighter | 86 |
| Ridge Racer | 101 |
| Pong | 150 |
| Tekken | 160 |
| Star Wars | 200 |
| the others | 256–674 |

Killer Instinct doesn't start (its hard-disk CHD isn't in the library).

## Decisions

- **The PS2 comes here** (`retroarch_level = 16`, commit 887994e). 30 s of game time
  is mostly the BIOS screen and the intros, so the numbers above say little about
  the heavy scenes: the decision trusts what is known of PCSX2 on the Deck, which
  runs most of the PS2 library at full speed.
- The DS and the 3DS are played here (the desktop and the legion leave them out).
- No arcade games here yet (only the desktop keeps them); when they come, Breakout
  and Daytona USA are under the margin.
