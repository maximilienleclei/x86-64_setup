# deck

Steam Deck, Zen 2 4 cores, RDNA 2 APU, 1280x800. `retroarch_level = 18`: the 2D
systems, PS1, arcade, DS, N64, Dreamcast, PSP, GameCube/Wii, 3DS, PS2, Xbox and Wii U, nothing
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

Killer Instinct wasn't measured: its hard-disk CHD (`kinst/kinst.chd`, beside `kinst.zip`) came to the library after this run.

## Xbox, 2026-12-11 (xemu, the full Philips CRT look)

| Game | Run | fps |
| --- | --- | --- |
| Ninja Gaiden | normal speed, boot and intro | 60.0 throughout |
| Ninja Gaiden | uncapped, sound muted | 198.7 |
| Forza Motorsport | uncapped, sound muted, frames 1200–7200 | 212.9 |

xemu may keep its own clock in real time, so the uncapped numbers can overstate the
margin; the normal-speed run is the one that counts.

## Wii U, 2026-12-11 (Cemu, plain picture, normal speed)

| Game | Run | fps |
| --- | --- | --- |
| Mario Kart 8 | title, menus | 59.65–60.21 |
| Mario Kart 8 | demo races, several courses | 59.73–60.21; 57.7 once, a course's first frame |
| Mario Kart 8 | own race | 57.7 in the opening flyover, then 59.9–60.1 |
| Xenoblade Chronicles X (30 fps) | opening, in-engine scenes, character creation, 2 min in the first forest | 30.00–30.18 |
| Breath of the Wild (EUR, update v208 = 1.5.0, DLC) | intro, Shrine of Resurrection | 58.7–60.2 |
| Super Mario Maker (update v208) | save creation, the opening course | 59.92–60.01 |

The lows are first-time shader compiles (Cemu keeps them for the next run). Once, the
first launch of Mario Kart 8, the GPU dropped out as its menu opened ("device lost",
RetroArch closed); it didn't come back over four more launches and about 20 minutes.
Breath of the Wild's first two launches closed RetroArch as A was pressed on the title
screen (no log); the next three went through. Its outdoors (the Great Plateau) wasn't
reached.

The library's Wii U games are `.wua` archives (Cemu's ZArchive: the decrypted game, with
its update and DLC when it has them, in one compressed file), made 2026-12-11 from the
`.wux` disc images: those keep the disc's encryption and filler, so they don't compress.
Splatoon stays a `.wux`. To make one: JWUDTool's `-decrypt` (Java; the Wii U common key and
the disc's key, both in `system/Cemu/keys.txt`) gives the disc's partitions; each `GM<title id>`
one is a title (skip `00050010…`, system titles), renamed `<title id>_v<version>` (from its
`meta/meta.xml`), and the folder holding them goes through Exzap/ZArchive's `zarchive`.

## Decisions

- **The PS2 comes here** (`retroarch_level = 16`, commit 887994e). 30 s of game time
  is mostly the BIOS screen and the intros, so the numbers above say little about
  the heavy scenes: the decision trusts what is known of PCSX2 on the Deck, which
  runs most of the PS2 library at full speed.
- **The Xbox comes here** (`retroarch_level = 17`; xemu now follows the PS2's core in
  `config/emulator.toml`). The tablet can't have it: xemu has no Android build.
- **The Wii U comes here** (`retroarch_level = 18`; Cemu now follows xemu in
  `config/emulator.toml`). Breath of the Wild's outdoors is unverified.
- **The Xbox 360 stays off** (not measured, 2026-12-11): on the Deck, Xenia's community list
  has Gears of War with texture faults and Forza Motorsport 4 stuttering; the desktop and the
  legion play it.
- **The PS3 stays off** (not measured, 2026-12-11): handheld reports have the Deck's 4-core
  processor dropping frames in the demanding games, and the library's are (Uncharted, The Last
  of Us, Metal Gear Solid 4, God of War III); the desktop and the legion play it.
- The DS and the 3DS are played here (the desktop and the legion leave them out).
- No arcade games here yet (only the desktop keeps them); when they come, Breakout
  and Daytona USA are under the margin.
