# Features

What this repository sets up on my four machines. Not every machine has everything; **(desktop)** and the like
mark what only some have. How it works: [`doc/ARCHITECTURE.md`](doc/ARCHITECTURE.md).

## The system

- **Whole system from one repository**: packages, settings, apps and desktop, with one command.
- **Update beside the running system**: a new image is built while you work, and used from the next boot.
- **Clean root at every boot**: only the folders listed in the configuration persist.
- **Safe publishing**: boot files are checked, then replaced only if the whole build succeeded, with rollback.
- **Previous build in the boot menu**: one entry back if the new one doesn't work, with the failed boot's logs.
- **Easy Anti-Cheat boot entry**: CachyOS's signed kernel beside the usual one, for Secure Boot **(desktop, legion)**.
- **Restart into Windows**: in the menu while a disk with Windows is plugged in; it starts once, then the usual boot menu is back.
- **The right time after Windows**: the hardware clock keeps local time, as Windows sets it; Linux writes it back at each shutdown once the network's time came.
- **The time zone follows you**: the country the Wi-Fi access points around say they are in, at each network
  joined; in a country of several zones, a Wi-Fi position, else you're asked once.
- **Disk encryption**: LUKS2, with Btrfs on it.
- **One password everywhere**: one command changes the login and disk password, and the other machines follow at
  their next build.
- **Per-machine configuration**: shared settings, with each machine's own merged over them.
- **No AUR**: packages missing from the repositories are built from recipes kept here, several of them following
  their project's newest release.
- **Patched packages**: rebuilt with their patch after each upgrade.
- **Install USB**: builds and flashes a live image with Wi-Fi setup and a coding agent on board.
- **Health check**: `x86-64-setup-check` lists what is missing or broken, and how to fix it.
- **Tests and linting**: about 950 tests that need no root and change nothing.

## Data and backups

- **Hourly snapshots** of the persisted data, kept 48 hours (the oldest go sooner when the disk has less than 50 GiB free); the game and music libraries are left out, so a deleted game or album frees its room at once.
- **Hard drives kept fast**: each night, files in pieces are put back in one and scattered games, series and albums rewritten side by side (not those Proton Drive syncs).
- **Nightly backups** to Proton Drive, a week kept, restored with one command to any of those days.
- **Backup guard**: nothing is packed or deleted if half the files suddenly disappeared.
- **Backup size warning**: a notification names the largest folders when a backup is larger than usual.
- **Machine identity kept**: SSH key, network node and the like survive a reinstall.
- **Git checkouts restored**: a synced project gets its `.git` back on each machine.
- **Extra drives** mounted by name, USB ones when plugged in, and unmounted from Dolphin without a password.

## Proton Drive client

Third-party, built on [kosidhar/proton-drive](https://github.com/kosidhar/proton-drive) and Proton's SDK.

- **Two-way sync** with a plain folder, or chosen folders of the home.
- **Choose files**: a window to tick what is kept on this computer; the rest stays online.
- **Nothing left behind**: a folder made online-only leaves no empty folders, a Mac's `.DS_Store` files in it going too.
- **Tray icon** with the sync status, telling files moving from a mere check for changes, and a command line (`proton_drive`).
- **Fast propagation**: machines tell each other when something changed.
- **Local by default where wanted**: in chosen folders, new files upload only when published.
- **Conflict guards**: a file changed elsewhere isn't lost to a deletion here.
- **Missing folder guard**: a synced folder gone, emptied or replaced by another (a disk not mounted) deletes nothing in Proton Drive until it is back or you say what to do.
- **Folders on another drive**: a synced folder can live on a hard drive; while that drive is missing, the folder is left out, both ways.
- **Disk space reserve**: downloads leave 5 GB free; one that doesn't fit waits, said in the tray, until something is deleted.

## App sandboxes

- **Most desktop apps isolated** with bubblewrap: each sees its own home, not yours.
- **Filtered D-Bus**: a sandbox never gets the session bus itself.
- **Shared building blocks**: a launcher reads as the list of what its app may access.
- **Links and files open outside** the sandbox, through the desktop portal.
- **Sandboxed apps**: Brave, Discord, Nextcloud, Nicotine+, Proton Pass, Proton VPN, qBittorrent, RetroArch,
  Signal, Steam, WeChat, the emulators, and more.

## Digital Play Interface (games)

- **One library for every game**: Windows, emulated and arcade, with artwork.
- **Full controller support**, beside keyboard and mouse; only player 1 moves through the interface.
- **The controllers connected**, P1, P2, ... above Play, each in its player's colour (Smash Bros.' eight, then eight
  more), each but P1's with its last button press popping up and fading, as games show it (Xbox's and PlayStation's
  looks side by side, whatever controller pressed it; the shoulders, triggers and sticks as each names them, Nintendo
  included, each glyph in its shape); one unplugged, the players after it move up.
- **The Deck's own controls a player only alone**: another controller connected, they're none **(deck)**.
- **The other players walk their label about** while P1 picks a game: their d-pad or left stick takes it anywhere on
  the page on little legs, where it stays, their right stick turning it all the way round (it keeps the angle); L1 + R1 dashes forward collecting the rings laid ahead,
  L2 + R2 kicks the label it faces and touches, P1's too (the ball: no legs): it flies off, bounces off the edges and lands inside them; one
  that becomes P1 runs back collecting rings, the last one on its place.
- **A secret combo to become P1**, on any controller: the face buttons top, bottom, left, right, three times over
  (by place); the two dash to each other's place, collecting rings, wherever they are (P1 kicked out there included).
- **Type to search**: typing a letter anywhere in the interface searches the game list for it.
- **Windows games without the Steam client**: Proton in a sandbox that sees only the game's folder, each started as Steam
  starts it (its program, arguments and folder, kept for offline), even one not bought on Steam (its Steam app found
  in its folder, or by name and confirmed), a guess only for a game Steam doesn't know.
- **Games that only run in Windows**: Play restarts into the plugged-in USB SSD's Windows, once it has asked; Fortnite's into the Easy Anti-Cheat boot entry **(desktop, legion)**.
- **The newest Proton with each build**, and a button per game to go back to the last one that worked, saves kept.
- **The newest DLSS or FSR 4 in every Windows game**, chosen from the game's own files at each start, offline too:
  NVIDIA's newest DLSS in place of a game's older one **(legion)**; FSR 4 in place of FSR 3.1, and through OptiScaler
  (offline, picked as DLSS in the game) in a game without it **(desktop)**. Never NVIDIA's neural rendering.
- **What other players suggest** for a Windows game that won't run well (ProtonDB): a Proton version and launch options, to pick and combine; a dot on the button says there are some. And, for one that won't start, the fixes single players found, why it closed and what's worth a try.
- **Automatic setup**: finds the game's executable and runs its redistributables.
- **Games that need no installer**: put the folder in the library, and Play finds what to run.
- **Online or offline per game**: no network unless you allow it. Steam games I bought start without Steam when
  offline, and through the real client when they need it online.
- **Rankings** merged from many sources: the list sorts by how many rank a game.
- **Sort by size**: the list's biggest games first, by what their download takes.
- **Sort either way**: Date, A-Z or Size pressed again sorts the other way round; once more, back.
- **Back to the start**: B or Escape clears the platform, the drive and the search, and sorts by Date again.
- **Updating**: a list of only the games being downloaded, copied, moved, updated or deleted, the running ones first.
- **Cloud**: a list of only the games to download (Proton Drive, Steam, a torrent) that no machine has, in its home or on a drive (choosing it lets go of a Home or drive opened in the storage panel).
- **Games on another machine only** have yellow names in every list if it's on the direct cable (fast to copy), else dark orange.
- **Storage across machines**: see, copy, move and delete games on any drive of any machine.
- **What is on a drive**: open a machine or a drive to see only its games in the list, with the platform and order chosen.
- **Downloads** from Steam, Proton Drive or qBittorrent.
- **Updates for online games**: a Steam game set to play online whose copy is behind Steam reads Update instead of Play; Update brings every copy up to date, on every drive and machine: one off or unplugged updates itself once back, the interface open or not.
- **Games added to Proton Drive stay**: a game put in a machine's library is uploaded and stays kept on that machine.
- **Hard drives kept from filling up**: a download or copy that would leave a hard drive under 5% free asks to confirm first.
- **Downloads and copies at once**: one download per machine and one job per drive at a time, the rest queued until their turn.
- **Downloads and copies pause while you play**: a game started from the interface has this machine's disks and connection to itself; its jobs, and the Steam updates done in the background, go on once it ends.
- **Ankama Launcher**, its Windows build through Proton, seeing only its games' folders: Download in the library makes a Dofus game's folder and opens it, Play opens it.
- **Battle.net**, Blizzard's Windows app through Proton, seeing only its games' folders: Download in the library makes a game's folder and opens it, Play opens it.
- **Epic Games Launcher**, in a sandbox of its own with the games it runs, Fortnite too (its anti-cheat: **desktop, legion**): Download in the library makes a game's folder and opens it, Play opens it.
- **Roblox**, through Sober in a sandbox that sees only the game's folder: Play opens it, and so does Play on its website.
- **Launchers' games go on the USB SSD only**: Epic's, Battle.net's, Ankama's and Roblox.
- **A launcher installs any of its games by itself**: opened with the USB SSD plugged in, it finds a folder there for each of its games in the library; those it left empty are gone once it closes.
- **A launcher's games on the USB SSD are ready on every machine**: what Epic or the Ankama Launcher installed there on one is known to the others' too.
- **A game a launcher uninstalled leaves the library's installed games**, and the empty folder its uninstaller leaves goes when the launcher closes.
- **Save sync**: saves are backed up after playing and restored on the next machine, with their history: every machine's backups, by which machine.

## Emulation

- **RetroArch** with one core per system, each machine getting those it runs at full speed.
- **Standalone emulators** for Switch **(desktop, legion, deck)**, and Switch 2, PS4 and PS5 **(desktop, legion)**.
- **Authentic looks**: CRT and handheld shaders per platform, the CRT a flat screen with rounded corners, with a tool to measure their speed.
- **Old Windows games on a CRT too**: those drawn for one play at their own resolution with RetroArch's CRT shader.
- **Every Windows game full screen** (but those made for a window: OneShot, Rusty's Retirement, the idle games, Windows' own, Aseprite); one that stays smaller starts again at once scaled to fill the screen (whole pixels
  when it can, never sharpened), and always so from then on.
- **RetroArch at each game's own frame rate** where the screen has VRR, **in HDR** with a CRT or handheld shader.
- **Old games translated and fixed**: recipes with checksums, and patches, to build them from your own dumps.
- **Same saves everywhere**: PCs through Proton Drive, Android devices through Syncthing.
- **A game added to the library reaches the Android devices within seconds** **(desktop)**.
- **Android playlists** kept up to date, in release order **(desktop)**.
- **Names Android refuses** (`:` and others) shown to it with look-alikes, the real files untouched **(desktop)**.

## Controllers and TV

- **Every controller plays the same**: buttons go by their position, as on an Xbox controller, whatever is printed
  on them; the community's controller database, newest at each build, knows the ones SDL itself doesn't.
- **One combo to leave any game**: Start + Select, on any controller, whatever started the game.
- **A game is over once its windows are**: what it leaves running (a crash reporter, a helper) is ended when no window of it comes back within 30 s.
- **As many players as controllers**: in emulated games, each controller on at launch is a player, and no more; in
  Switch games too (each one bound at launch, Switch A on the bottom button) and PS4 games, up to 4. PS5 games: one.
- **One player order everywhere**: the players' order above Play is the order in every game, emulated or Windows
  (there, each controller an Xbox 360 one, as Steam Input does it).
- **Every player in Rewired games** (Boomerang Fu, ...): up to 8, not 4, set up by itself before the game starts.
- **Two Joy-Cons, one controller**: a left and a right pair as they connect, nothing to press, in the games as above Play.
- **Pointer hidden in games** after 5 s without moving the mouse, so it isn't left over a game played with a controller.
- **Home opens the game library**, fullscreen, on any controller (the Steam button on the Deck); open already, it comes
  to the front, fullscreen.
- **TV profile**: a Sony TV gets its display settings whichever input format it reports.
- **VRR in games, HDR in games that draw in it**: on the AOC monitor **(desktop)** and the built-in screen on mains
  power **(legion)**; on the Sony TV, both only in games that draw in HDR (VRR alone costs it its sound).
- **TV screensaver**: Wikimedia Commons' Featured pictures, Quality and Valued images, instead of losing signal and sound.
- **TV back by itself** when NVIDIA's driver freezes its picture or the TV wakes from standby (it says so over its IP control; else when you come back after half an hour away): the HDMI link restarts **(legion)**.
- **Racing gear**: G29 wheel settings, and a handbrake seen as a joystick **(desktop)**.

## AI

- **Coding agents**: Claude Code, Codex and Pi, installed and configured.
- **Local models on every machine**, each with an engine and model sized for it.
- **One model split across two machines**, over a direct cable, with a context of a million tokens **(desktop, legion)**.
- **Borrowed models**: any machine can use the desktop's and Legion's, over SSH.
- **Load on demand**: choosing a model in Pi loads it, closing Pi frees the memory, and so do 30 minutes without a message.
- **Sandbox for local models**: no network except requests you approve, and only the project is writable.
- **Pi Remote**: start and use the desktop's Pi sessions from the phone **(desktop)**.

## Between devices

- **Clipboard Sync**: one clipboard for text, images and files, on computers and Android.
- **Remote control** of any machine's screen from another's menu, over the private network only.

## Network

- **Own Tailscale coordination server** (Headscale), with its certificate, DNS and router ports kept up to date
  **(desktop)**.
- **Tailscale and Proton VPN together**, Tailscale's traffic going through the VPN.
- **VPN watchdog**: reconnects Proton VPN when it hangs, or within minutes once the network is back.
- **Forwarded port** handed to Nicotine+ or qBittorrent, whichever needs it; on the **desktop**, Nicotine+ has a
  Proton VPN tunnel and a forwarded port of its own, so both take incoming connections at once.
- **Post-quantum SSH host keys** between the machines.
- **No trust in eMudhra's certificates**, a compromised authority.
- **Firewall**: nothing comes in unasked but through the private network, the VPN's forwarded port, Steam on the
  local network and the desktop's public services; LLMNR off.
- **SSH by key only**, and only over the private network.
- **The direct cable kept at 2.5 Gb/s**: reset when it comes up at 100 Mb/s after a suspend, a notification when three resets don't fix it **(desktop, legion)**.
- **Games copied over the direct cable** while it's plugged in: SSH between the two goes over it, about 230 MB/s
  instead of 131 over Wi-Fi **(desktop, legion)**.

## Media and web

- **Jellyfin server** in a rootless container, updated daily **(desktop)**.
- **Jellyfin from the internet** behind a secret address, its administration refused there **(desktop)**.
- **Jellyfin pared down** for every client: no "More from" or "More Like This", music with only Albums, Artists (the artist folders, not every featured artist), Playlists and Songs, movies, shows and Home with no tabs, no Playlists library, no favorites **(desktop)**.
- **New music in Jellyfin within two minutes** of it arriving, however long the downloads keep going **(desktop)**.
- **Albums named after their folder** in Jellyfin, each under its artist folder **(desktop)**.
- **Each song once in Jellyfin**: the Dolby Atmos version of a track also saved in stereo is left out, so every client plays the stereo one **(desktop)**.
- **Waves for music**: a sandboxed app that saves albums from your own TIDAL account into the library, each with its cover at its original size beside its tracks and inside them, synced lyrics inside them too, track numbers of two digits and no 🅴 or edition labels ("Dolby Atmos", "Explicit", "Deluxe", "5 Year Anniversary Edition", "Bonus Track Version", ...) in titles **(desktop, legion)**.
- **Lavender for lyrics**: synced lyrics for the whole library, written inside each track; Waves asks it first **(desktop, legion)**.
- **Atmos passthrough** to the TV, with a desktop player **(legion)**.
- **Dolby Atmos music while the soundbar's rear speakers are on**: the TV's Jellyfin app and legion's Jellyfin Desktop play the Atmos version of a track also saved in stereo, the stereo one otherwise, through Jellyfin's Atmos entrance (port 8095); the soundbar says when the rears come and go, through the TV **(desktop, legion)**.
- **qBittorrent follows moved games**, so that they keep seeding.
- **qBittorrent gives the hard drives way**: nothing moves while they are repaired at night or Jellyfin plays; otherwise 8 MB/s up.
- **Torrent search** inside qBittorrent, switched on by the build; the search plugins are yours to choose.
- **Downloads tidied by a coding agent**: a skill that proposes names and folders, and applies what you approve.
- **Nicotine+ for music**: a sandboxed Soulseek client, good for rare, live and out-of-print recordings.
- **Dolby Atmos albums findable on Soulseek**: each is shared once more as "<Artist> - <Album> [Dolby Atmos]", the folders left as they are.
- **One music library**: on the HDD, where Jellyfin reads it and Nicotine+ downloads to it, synced through Proton Drive **(desktop)**.
- **Brave without the extras**: no rewards, wallet, AI, news or telemetry.
- **Web apps**: websites with their own menu entry and icon.
- **Media rankings published** from browser bookmarks to a public repository **(desktop)**.

## KDE Plasma desktop

- **Translucent KDE apps, panel and menus**, with text and icons kept solid; less so over another window or maximized, with what is behind blurred (solid then on **macbook**).
- **Flat application launcher**, modified from KDE's.
- **Panel repair**: the taskbar is put back if lost, and stays on the right screen.
- **Tray icons stay put**: Bluetooth, notifications, network, battery and **(deck)** the virtual keyboard's Input Method stay in the tray when off or idle, not behind its arrow.
- **Dark theme**, in the sandboxed Qt apps too.
- **Night Light** from sunset to sunrise, computed offline.
- **French accented letters on the numpad**.
- **Passwordless wallet**: KWallet opens by itself, for every app that stores secrets.
- **Bug fixes** to KWin, KRDP, the network icon, the weather widget and popups, as patches.

## Hardware

- **80% battery limit**, with a menu entry to switch it to 100% **(legion, macbook, deck)**.
- **Interruptible sleep or shutdown at 25% battery**, whichever the machine does reliably **(legion, macbook, deck)**.
- **MT7927 Bluetooth firmware**, which `linux-firmware` lacks **(legion)**.
- **Paired controllers reconnect after sleep**: the MT7927 stopped listening for them on waking **(legion)**.
- **Logitech K400 Plus touchpad scrolls naturally**, slowed to a quarter, on every machine.
- **Bose headphones on SBC, playback only**: no crackling in games (AAC crackled), no microphone mode switch.
- **Charge limit and power tuning** for an Intel MacBook **(macbook)**.
- **Wi-Fi and Bluetooth fixes**: power saving, autosuspend and bad firmware **(desktop)**.
- **Wi-Fi without power saving**, which stalled the MT7927 for hours **(legion)**.
- **Responsive during downloads**: disk writes tuned so that big downloads don't slow the rest.
