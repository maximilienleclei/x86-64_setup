# How the library is organized

The general rules. A library's own folders, choices and exceptions go in
`private/clean_torrents/local.md`, which wins where the two differ. The examples are freely
shared works, or made up.

## Everywhere

- **The name shown in qBittorrent** is the work's proper title; the folder and the file spell it the
  same way, with its real punctuation (`Sita Sings the Blues`; colons are fine on these drives). No
  versions, sizes, formats, group tags or language labels.
- Part of a work says which: `Example Show (Season 3)`, `Example Show (Seasons 1–10)`. Ranges use an
  en dash.
- **The save path is the folder that holds the work** (its category, platform or artist), so a
  torrent's top level is the work itself, never a folder wrapped around it.
- **`zZzZz/` holds everything that isn't the main content** (extras, samples, text files, artbooks,
  soundtracks), so it sorts last. It sits *beside* the work, never inside it, with one folder per
  work: `Movies/zZzZz/Big Buck Bunny/poster.png` beside `Movies/Big Buck Bunny.mkv`. Programs that
  scan the library skip it.
- A file nobody wants is moved to `zZzZz/<Work>/` and unselected in qBittorrent, not deleted under
  it: the torrent keeps seeding the rest.

## Video

One folder per category, each a Jellyfin library (`Documentary`, `Animated Movie`, `Live-Action Series`, ...).

- The category goes by the work's original language, so anime has its own:
  `Animated Japanese Series/Example Show/Season 01/Example Show S01E01.mkv`.
- **Movies**: `<category>/<Title>.<ext>`, directly in the category, no folder of their own. A
  subtitle file sits beside it under the same name: `Big Buck Bunny.mkv`, `Big Buck Bunny.srt`.
- **Series**: `<category>/<Show>/Season NN/<Show> SNNEMM.<ext>`, no episode title or tags. A double
  episode is `Example Show S01E01-E02.mkv`; subtitles sit beside their episode under its name.
- A torrent of one season is saved in the show's folder, with `Season NN/` at its top. One of several
  seasons is saved in the category, with `<Show>/` at its top.
- Videos no online database knows get their metadata from a pack (`torrents.py metadata`).

## Games

Platform folders are `YYYYMMDD Platform`, the date being the platform's release, so that they sort
in history's order (the Digital Play Interface reads them: `play/scan.py`):

```
content/
├── 19851120 Windows/
│   ├── SuperTuxKart/              one folder per game, the game's files at its top
│   └── zZzZz/SuperTuxKart/        its soundtrack, artbook, ...
├── 19890421 Game Boy/
│   └── Example Game.gb            a one-file game has no folder
└── 19941203 PlayStation/
    └── Example Game/              a game of several files has one, the files named after it
        ├── Example Game.cue
        └── Example Game (Track 01).bin
```

- A drive can hold platform folders too: an empty file `consume#play#digital#content` at its root
  says so, and `consume#play#digital#content#YYYYMMDD Platform` says the drive *is* that folder.
- **Windows**: when one subfolder holds the whole game, its content moves up to the top (the plan's
  `"lift"`). **Nothing inside the game is renamed or rearranged**: its exe, libraries and data keep
  their places relative to each other, or it no longer runs. If it isn't clear which folder is the
  game, ask. One that comes as an installer is installed first, then tidied.
- **Switch**: `<Title>.nsp` and its update `<Title>.update.nsp`, side by side.
- Renaming the files of a `.cue` or `.gdi` means changing the names written in it: ask first, as a
  torrent's can't be edited without breaking its seeding.
- **Arcade**: MAME's short names (`<rom>.zip`) are never changed; the emulators know games by them.

## Music

`<Artist>/<Album>/<NN>. <Track>.<ext>`, two-digit track numbers, no year, quality labels or artist
in the names, the cover beside the tracks. An album of several discs puts the disc first:
`<D>-<NN>. <Track>.<ext>`. Loose singles: `<Artist>/Singles/`.

- Two releases of one album (say Dolby Atmos `.m4a` and lossless `.flac`) share its folder, side by
  side; one cover.

- Nicotine+ saves a download as the sharer named its folder: the artist goes in the folder, not in
  each track's name, except on a compilation.
- Other files (logs, playlists, scans): deleted for music no torrent owns; moved to
  `<Artist>/zZzZz/<Album>/` for a torrent's, which keeps seeding.

## qBittorrent's quirks

- Renaming the files of a running torrent has crashed it: the helper stops it first, and starts it
  again after. Many `renameFile` calls in a row have too: prefer renaming folders.
- A `missingFiles` torrent can't be stopped, so the helper refuses it.
- A new version of the same work is a new torrent: add it stopped with the old one's save path, give
  it the same names, recheck (unchanged files are reused), start it, then remove the old one without
  its files.
