---
name: clean-torrents
description: Tidy up qBittorrent's torrents and Nicotine+'s music downloads so they match how the library is organized (name, save folder, folder structure, file names). Use when the user asks for help with their torrents, downloads, music downloads, qBittorrent or Nicotine+ in any wording, e.g. "help torrents", "clean qbittorrent", "sort my downloads", "tidy my music".
---

# Cleaning up the downloads: qBittorrent's torrents, Nicotine+'s music

Brings new downloads in line with the rest of the library, so that Jellyfin and the Digital Play
Interface find them, and torrents keep seeding from their new places.

Public, in this folder:
- `library-layout.md`: how the library is organized. **Read it first, every time.**
- `torrents.py`: the helper (`python3 -I torrents.py --help`): torrents through qBittorrent's Web
  API, music folders on disk.
- `settings.example.json`: the format of its settings.

Private, in the main checkout's `private/clean_torrents/` (gitignored; each file optional):
- `local.md`: this library's own folders, choices and special cases. **Read it next, if it is
  there**: where it differs from `library-layout.md`, it wins.
- `settings.json`: the folders the helper works in. Without it, only torrents work.
- `reviewed-music.txt`: the music folders already reviewed (the helper keeps it; torrents use a
  `clean` tag in qBittorrent instead).

**Never copy anything from the private files, or the name of anything in the library, into a
tracked file, a commit or anything sent outside this machine.**

## Steps

1. **Check qBittorrent is running here**: the helper says so if not. Its web interface only exists
   while the app is open; ask the user to open it rather than starting it yourself.
2. **List what needs looking at**: `python3 -I .claude/skills/clean-torrents/torrents.py list`
   shows every torrent not tagged `clean`, oldest first, with its files (`--files N` for more);
   `... torrents.py music` every album folder not yet reviewed and not owned by a torrent. The
   output can be long: write it to a temporary file and read it there.
3. **Look at the destination**: `ls` the target folder to match how similar works are already
   stored. Identify each work from its files and name; if it is unclear what it is, ask instead of
   guessing.
4. **Propose, don't act.** For each torrent, one short block: current name → proposed name, current
   location → proposed location, and the renames (summarized when they follow one pattern: "76
   episodes → `Season 01/<Show> S01E01.mkv` …", plus "3 files to `zZzZz/`"). Say when a torrent
   already conforms and only needs the tag. For many, go in batches of about 10.
5. **Apply what the user approves**: write the plan as JSON (format in the helper's docstring), run
   `apply PLAN --dry-run`, check the printed steps, then `apply PLAN`. Renames leave empty folders
   behind: once qBittorrent is done, remove them with `find <content_path> -depth -type d -empty
   -delete`. What was applied is marked reviewed and not listed again. One the user wants left as
   it is: `mark HASH` or `mark-music FOLDER`.
6. **Metadata packs**: `torrents.py metadata` lists what the packs hold for episodes now on disk
   and not yet in the show's folder; `metadata --apply` copies it.
7. **Learn from corrections.** When the user changes a proposal or states a preference, write it in
   `private/clean_torrents/local.md` (rule plus the example) before moving on, and tell them in one
   line. Only a rule that is general goes to `library-layout.md`, with a neutral example.

## Safety

- All changes go through the helper, never `mv` by hand: for a torrent it goes through qBittorrent,
  which then keeps seeding from the new paths; for music it refuses a folder a torrent owns, one
  changed in the last 10 minutes (Nicotine+ may still be downloading into it) and overwriting.
- A move between drives copies everything (can be hundreds of GB): say the size and check free space
  on the destination (`df -h`) before proposing it.
- Never rename or rearrange a game's own files. Before renaming or moving a game that is in the
  Digital Play Interface's launch config (`data/launch.json`), tell the user: its entry points at
  the old path.
- A torrent in state `missingFiles` or `moving`: report it, don't touch it.
- A stopped torrent may have no files on disk (`on_disk: false`): tidy its names and paths all the
  same, but say so, and don't propose deleting it.
- The helper logs in once per run. If a login is refused, stop: repeated failures ban 127.0.0.1 for
  a while. The password file is never printed.
- Background on the API: `doc/RECIPES.md`, "Script the running qBittorrent".
