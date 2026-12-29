# desktop

Every RetroArch core (`retroarch_level = 20`) but the DS's and the 3DS's
(`retroarch_exclude = ["melondsds", "azahar"]`: touchscreen and two screens, played on
the Deck and the phones), with the shared presets, the ladders' top rungs, on every
platform.

## Results

**2026-12-09**: every platform it takes, one game each, at the best looks, far above
75 fps: the same class of machine as the legion ([legion.md](legion.md)), whose
numbers stand for both.

## The arcade games

The desktop is the one PC with arcade games: they stay on it, not uploaded (the
game library is frozen, `proton_drive_frozen`; arcade games are kept local by
choice), but for the five computer and circuit games below, published to Proton
Drive on 2026-12-13 (the user's choice): the cloud's arcade folder holds only them.
The Android devices get the arcade games from its folder through Syncthing. It keeps:

- the 46 arcade games that open a series in the Digital Play Interface's game list, plus `neogeo.zip` (the Neo
  Geo BIOS);
- three computer games on MAME (folders, each started by its `.cmd`; RECIPES.md, "A
  MAME computer game"): `spacewar` (Spacewar! 2b on MAME's PDP-1), `icss`
  (Mass:Werk's Computer Space simulation on the PDP-1) and `oregon` (The Oregon
  Trail of 1975 on MAME's Apple IIe);
- `pong.zip` and `breakout.zip`, empty: MAME draws those machines from their
  circuits (netlists), with no ROM.

Killer Instinct (`kinst.zip`) wasn't measured: its hard disk (a CHD, `kinst/kinst.chd`
beside it) came to the library after this run. The Android devices leave it out: 30–37 fps
on the tablet (AArch64_setup's `retroarch.md` §5).

Legion, the MacBook and the Deck have no arcade games yet. They can get them now: the
five published ones from Proton Drive, the others with the Digital Play Interface's
qBittorrent Download (the MAME ROMs and CHDs torrents, as the desktop lays them out).
