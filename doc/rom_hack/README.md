# ROM hacks

How I build the versions of old games that I play: the original game, translated faithfully where it needs it, its
bugs fixed as its developers intended, and nothing added or rebalanced.

No game is here, and no one else's patch: bring your own dump of the base game, get each patch from its author, and
apply them in the order given. The patches in [`patch/`](patch/) are mine.

## How to

1. Check your dump's CRC32 against the base game's. For Family Computer games it is that of the file without its
   16-byte header, the part that No-Intro's lists describe (disk games, `.fds`, have none).
2. Apply the patches in order, each to the result of the one before, with any tool that does `.ips`, `.bps` and `.ups`.
3. Check the result's CRC32, counted the same way. If it matches, you have the same file as I do.

Each of these was rebuilt this way and gave the checksum listed. Most have **not been played through** since.

Most patches are on [romhacking.net](https://www.romhacking.net/); "mine" is in `patch/`.

## Family Computer

| Game | Base game (CRC32) | Patches, in order | Result |
| --- | --- | --- | --- |
| Dragon Quest | Dragon Warrior (USA) (Rev 1) `2545214c` | Delocalized & Restored 1.23 (Chicken Knife, Translation Quest), with its `no_hero_dodge`, `original_sleep`, `original_battle_text_engine`; mine: `dq1_original_design` | `e6910d92` |
| Dragon Quest II | Dragon Warrior II (USA) `8c5a784e` | Delocalized & Restored 1.26 (same authors), with its `no_hill_pause`, `strange_dance_25%_revert`, `original_flyra_system`, `original_priest_formulas`, `original_spells_revert`, `original_ally_targeting`, `original_monsters_revert`, `original_drops_revert`; mine: `dq2_original_run`, `dq2_japanese_palette` | `888e80bc` |
| Dragon Quest III | Dragon Warrior III (USA) `a86a5318` | Delocalized & Restored 1.18 (same authors), with its `fight_run_menu_revert`, `seed_mp_revert`, `zombie_killer_undead_revert`, `green_dragon_statues`, `no_hill_pause`; mine: `dq3_original_dragon_killer` | `87f17fdd` |
| Dragon Quest IV | Dragon Warrior IV (USA) `506e259d` | Delocalized & Restored 1.09 (Chicken Knife), with its `appropriate_party_access_revert`, `manual_control_revert`, `original_minea_hp_revert`, `stray_metal_armor_price_revert`, `wings_revert`, `no_hill_pause`; mine: `dq4_original_design` | `95a536e3` |
| Final Fantasy | Final Fantasy (USA) `cebd2a31` | Final Fantasy Restored 1.0; 2019 Script Port 1.3 (Chaos Rush); Restored's `New Music Off` and `M.Def Fix - MK+MA only`; mine: `ff1_original_design`, `ff1_original_menus` | `97f0bc37` |
| Final Fantasy II | Final Fantasy II (Japan) `d29db3c7` | English translation 2.2b (Chaos Rush); Final Fantasy II Restored 1.0d, its `Bug Fix` patch only (Red Mage Joe, abw); mine: `ff2_original_ultima` | `98ff0078` |
| Final Fantasy III | Final Fantasy III (Japan) `57e220d0` | English translation 1.3 (Chaos Rush) | `db15aae8` |
| Mother | EarthBound Beginnings (USA, Europe) (Virtual Console) `53a9e2ba`, its header replaced by `4E45531A 10204200 00000000 00000000` | MOTHER Restored 2.0 (pancakes; Tomato's translation); mine: `mother_no_easy_ring` | `e9346e34` |

What mine do, all of them putting back what the original did:

- `dq1_original_design`: the Metal Slime's experience, and a Warrior's Ring that does nothing.
- `dq2_original_run`: the odds of running away. `dq2_japanese_palette`: one colour, as in Japan.
- `dq3_original_dragon_killer`: the Dragon Killer's six targets.
- `dq4_original_design`: who may enter the World Tree, and the house and large tree tiles.
- `ff1_original_design`: no dash, and the original battle speed. `ff1_original_menus`: no Buy 10, no Magic Defense on
  the status screen, no question before Warp and Exit, the original order of the items.
- `ff2_original_ultima`: Ultima, whose power no longer grows.
- `mother_no_easy_ring`: no Easy Ring, an addition of the Game Boy Advance translation.

## Super Famicom

| Game | Base game (CRC32) | Patches, in order | Result |
| --- | --- | --- | --- |
| Dragon Quest V | Dragon Quest V - Tenkuu no Hanayome (Japan) `bc955f3b` | English translation 2.01 (DeJap, Parodius Translations), for a headered ROM (below) | `9400cb3c` |
| Dragon Quest VI | Dragon Quest VI - Maboroshi no Daichi (Japan) `33304519` | [Pegazaru version 0.90](https://github.com/cleartonic/dq6_pegazaru) (cleartonic) | `8d044178` |
| Final Fantasy IV | Final Fantasy IV (Japan) `21027c5d`, not Rev 1 | J2Evisceration (Spooniest), then the base game's own bytes put back at 0x7FC0-0x7FD4 (its title) | `2f9c4465` |
| Final Fantasy V | Final Fantasy V (Japan) `c1bc267d` | [Boco's Final Fantasy V](https://romhackplaza.org/romhacks/bocos-final-fantasy-v-snes), Phase 1 1.0 (Inu), with RPGe's translation 1.10 in it | `c8426d21` |
| Final Fantasy VI | Final Fantasy VI (Japan) `45ef5ac8` | English Retranslation 1.2b (RPG One), then its `ALL` (five bug fixes), both for a headered ROM (below) | `7ec72a6c` |
| Mother 2 | EarthBound (USA) `dc9bb451` | MOTHER 2: Perfect Edition 1.5 (CoolGuyBrendyn, on ShadowOne333's MaternalBound) | `98008d9a` |

*For a headered ROM*: add 512 zero bytes at the start, apply the patches, remove them.

Two more, which I have as their authors' finished builds: A Link to the Past in Translation Quest's script-only 1.01,
and Chrono Trigger in Wakkoswami's retranslation 1.11 (KWhazit's script), its variant without gameplay changes.

## Game Boy, Game Boy Color, Game Boy Advance

| Game | Base game (CRC32) | Patches | Result |
| --- | --- | --- | --- |
| Mother 3 | Mother 3 (Japan) `42ac9cb9` | [English translation 1.3](http://mother3.fobby.net/) (Tomato and others) | `e73b0f7d` |
| Pokémon Red | Pokemon - Red Version (USA, Europe) (SGB Enhanced) `9f7fdd53` | Mine: `red_bugfixes.diff` | `90930b5f` |
| Pokémon Gold | Pokemon - Gold Version (USA, Europe) (SGB Enhanced) (GB Compatible) `6bde3c3e` | Mine: `gold_bugfixes.diff` | `ae09943b` |

The two Pokémon ones are changes to the source code of [pret](https://github.com/pret)'s disassemblies, which build the
original games byte for byte. They fix the bugs that pret documents: 72 of 94 in Red, 89 of 101 in Gold; the rest
doesn't apply, is a matter of taste, or can't be fixed safely. To build one, set up the disassembly as its `INSTALL.md`
says (with rgbds 1.0.4), then (the games are `pokered/pokered.gbc` and `pokegold/pokegold.gbc`):

```
git -C pokered checkout 1982c0c && git -C pokered apply /path/to/red_bugfixes.diff && make -C pokered red
git -C pokegold checkout 5141f8d && git -C pokegold apply /path/to/gold_bugfixes.diff && make -C pokegold gold
```

- A save of the original Red may not load in the fixed one, and Red's wild encounters and wandering characters behave
  as in Yellow where Yellow fixed them.
- Link battles between the fixed Gold and an original cartridge break.

Rhythm Tengoku is in English thanks to [Rhythm Heaven Advance](https://github.com/ShaffySwitcher/RhythmHeavenAdvance)
(ShaffySwitcher), and the Disk System's Metroid thanks to Alan Midas and Jordiway73.
