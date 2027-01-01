import base64
import importlib
import importlib.util
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

from util.testing import fake_build

PROJECT_ROOT = Path(__file__).resolve().parents[1]
app_services = importlib.import_module("build.nb_setup_app_services")

_spec = importlib.util.spec_from_file_location("jellyfin_mirror", PROJECT_ROOT / "config/app/Jellyfin/jellyfin_mirror.py")
mirror = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mirror)

LIBRARY = "/media/Animated English Movie"
SHOWS = "/media/Animated Japanese Series"


def movie(jid, name, tmdb=None, path=None, **user_data):
    return {"Id": jid, "Type": "Movie", "Name": name, "ProviderIds": {"Tmdb": tmdb} if tmdb else {},
            "Path": path or f"{LIBRARY}/{name}.mkv", "UserData": user_data, "ImageTags": {}}


def episode(jid, series_id, season, number, path, end=None, **user_data):
    return {"Id": jid, "Type": "Episode", "Name": f"E{number}", "SeriesId": series_id, "SeriesName": "Gintama",
            "ParentIndexNumber": season, "IndexNumber": number, "IndexNumberEnd": end,
            "Path": path, "UserData": user_data, "ImageTags": {}}


class FakeJellyfin:
    """The few API calls the mirror makes, over in-memory items."""

    def __init__(self, items, boxsets=None, max=True):
        self.max = max  # The user the devices log in with exists
        self.items = {i["Id"]: i for i in items}
        self.boxsets = boxsets or {}  # Collection id -> member ids
        self.images = {}  # (item id, type, index) -> bytes
        self.posted = []

    def request(self, method, path, params=None, body=None, content_type="application/json", raw=False):
        params = params or {}
        if method == "GET" and path == "/Users":
            return [{"Id": "admin", "Name": "admin", "Policy": {"IsAdministrator": True}},
                    *([{"Id": "user", "Name": "max", "Policy": {"IsAdministrator": False}}] if self.max else [])]
        if path == "/Library/VirtualFolders":
            return [{"Name": "Animated English Movie", "CollectionType": "movies", "Locations": [LIBRARY]},
                    {"Name": "Animated Japanese Series", "CollectionType": "tvshows", "Locations": [SHOWS]}]
        if path == "/ScheduledTasks":
            return [{"Key": "RefreshLibrary", "State": "Idle"}]
        if method == "GET" and path == "/Items":
            assert params.get("userId") == "user", "the watched state read is max's"
            if "parentId" in params:
                return {"Items": [self.items[i] for i in self.boxsets[params["parentId"]]]}
            boxsets = [{"Id": b, "Type": "BoxSet", "Name": b, "UserData": {}, "ImageTags": {}} for b in self.boxsets]
            return {"Items": list(self.items.values()) + boxsets}
        if method == "GET" and "/Images/" in path:
            _, _, jid, _, image_type, index = path.split("/")
            return self.images[(jid, image_type, int(index))], "image/jpeg"
        if method == "POST" and path.startswith("/UserItems/"):
            assert params.get("userId") == "user", "the watched state written is max's"
            jid = path.split("/")[2]
            if jid in self.items:  # Else a collection (only its favourite flag)
                self.items[jid]["UserData"] = dict(body)
                self.posted.append(jid)
            return None
        if method == "POST" and "/Images/" in path:
            parts = path.split("/")
            jid, image_type = parts[2], parts[4]
            index = int(parts[5]) if len(parts) > 5 else 0
            self.images[(jid, image_type, index)] = base64.b64decode(body)
            self.items[jid]["ImageTags"][image_type] = "uploaded"
            return None
        if method == "POST" and path == "/Collections":
            self.boxsets[params["name"]] = params["ids"].split(",")
            return {"Id": params["name"]}
        if method == "POST" and path.startswith("/Collections/"):
            self.boxsets[path.split("/")[2]] += params["ids"].split(",")
            return None
        raise AssertionError(f"unexpected call {method} {path}")

    def get(self, path, **params):
        return self.request("GET", path, params)

    def post(self, path, body=None, **params):
        return self.request("POST", path, params, body)


class MirrorPassTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.mirror_dir = root / "cloud/consume/app/Jellyfin"
        self.local = root / "app/Jellyfin/mirror"
        for patch in (mock.patch.object(mirror, "LOCAL_DIR", self.local),
                      mock.patch.object(mirror, "CONFIG_DIR", root / "app/Jellyfin/.config/jellyfin"),
                      mock.patch.object(mirror, "DATA_DIR", root / "app/Jellyfin/.local/share/jellyfin"),
                      mock.patch.object(mirror, "SETTINGS_DIR", root / "no-settings")):
            patch.start()
            self.addCleanup(patch.stop)
        mirror.write_json(self.mirror_dir / "state.json", mirror.empty_state())

    def run_pass(self, jellyfin):
        mirror.Pass(jellyfin, self.mirror_dir).run()
        return json.loads((self.mirror_dir / "state.json").read_text())

    def test_what_jellyfin_shows_is_mirrored_by_ids_with_its_art(self):
        jellyfin = FakeJellyfin([movie("a", "Toy Story", tmdb="862", Played=True, PlayCount=2)],
                                boxsets={"Toy Story Collection": ["a"]})
        jellyfin.items["a"]["ImageTags"] = {"Primary": "t1"}
        jellyfin.images[("a", "Primary", 0)] = b"poster"

        state = self.run_pass(jellyfin)

        entry = state["items"]["movie:tmdb=862"]
        self.assertTrue(entry["played"])
        self.assertEqual(entry["play_count"], 2)
        self.assertEqual(entry["path"], "Animated English Movie/Toy Story.mkv")
        self.assertEqual((self.mirror_dir / "art/movie/tmdb=862/Primary.jpg").read_bytes(), b"poster")
        self.assertEqual(state["collections"], {"Toy Story Collection": ["movie:tmdb=862"]})
        self.assertEqual(jellyfin.posted, [])  # Nothing saved for it yet: nothing restored

    def test_nothing_is_mirrored_or_restored_until_the_user_max_exists(self):
        jellyfin = FakeJellyfin([movie("a", "Toy Story", tmdb="862", Played=True)], max=False)
        state = self.run_pass(jellyfin)
        self.assertEqual(state["items"], {})
        self.assertEqual(jellyfin.posted, [])

    def test_a_fresh_jellyfin_gets_the_saved_state_back_even_under_another_file_name(self):
        old = FakeJellyfin([movie("a", "Toy Story", tmdb="862", Played=True, PlaybackPositionTicks=5)],
                           boxsets={"Toy Story Collection": ["a"]})
        old.items["a"]["ImageTags"] = {"Primary": "t1"}
        old.images[("a", "Primary", 0)] = b"poster"
        self.run_pass(old)

        # Another machine: empty bookkeeping, the film downloaded again under another name
        for name in ("known.json", "image_tags.json"):
            (self.local / name).unlink()
        new = FakeJellyfin([movie("b", "Toy Story (1995) 1080p", tmdb="862")])
        self.run_pass(new)

        self.assertTrue(new.items["b"]["UserData"]["Played"])
        self.assertEqual(new.items["b"]["UserData"]["PlaybackPositionTicks"], 5)
        self.assertEqual(new.images[("b", "Primary", 0)], b"poster")
        self.assertEqual(new.boxsets["Toy Story Collection"], ["b"])
        # The pass after: what it shows now is what was saved
        state = self.run_pass(new)
        self.assertTrue(state["items"]["movie:tmdb=862"]["played"])

    def test_media_missing_from_the_disk_keeps_its_entry_and_collection_place(self):
        jellyfin = FakeJellyfin([movie("a", "Toy Story", tmdb="862", Played=True),
                                 movie("c", "Toy Story 2", tmdb="863")],
                                boxsets={"Toy Story Collection": ["a", "c"]})
        self.run_pass(jellyfin)

        del jellyfin.items["a"]
        jellyfin.boxsets["Toy Story Collection"] = ["c"]
        state = self.run_pass(jellyfin)

        self.assertTrue(state["items"]["movie:tmdb=862"]["played"])
        self.assertEqual(state["collections"]["Toy Story Collection"], ["movie:tmdb=862", "movie:tmdb=863"])

    def test_two_files_of_one_episode_keep_their_own_state(self):
        series = {"Id": "s", "Type": "Series", "Name": "Gintama", "ProviderIds": {"Tvdb": "79895"},
                  "Path": f"{SHOWS}/Gintama", "UserData": {}, "ImageTags": {}}
        jellyfin = FakeJellyfin([
            series,
            episode("e1", "s", 1, 1, f"{SHOWS}/Gintama/S01E01.mkv", PlaybackPositionTicks=381),
            episode("e2", "s", 1, 1, f"{SHOWS}/Gintama/S01E01-E02.mkv", end=2),
            episode("e3", "s", 1, 1, f"{SHOWS}/Gintama/S01E01 (copy).mkv"),
        ])

        state = self.run_pass(jellyfin)

        self.assertEqual(state["items"]["series:tvdb=79895/S01E01"]["position"], 381)
        self.assertNotIn("position", state["items"]["series:tvdb=79895/S01E01-E02"])
        self.assertNotIn("position", state["items"]["path:Animated Japanese Series/Gintama/S01E01 (copy).mkv"])
        self.assertEqual(jellyfin.posted, [])  # None got another one's state

    def test_a_new_item_waits_for_its_art_to_arrive_through_proton_drive(self):
        old = FakeJellyfin([movie("a", "Toy Story", tmdb="862", Played=True)])
        old.items["a"]["ImageTags"] = {"Primary": "t1"}
        old.images[("a", "Primary", 0)] = b"poster"
        self.run_pass(old)
        (self.mirror_dir / "art/movie/tmdb=862/Primary.jpg").unlink()  # Not synced yet
        for name in ("known.json", "image_tags.json"):
            (self.local / name).unlink()

        new = FakeJellyfin([movie("b", "Toy Story", tmdb="862")])
        state = self.run_pass(new)

        self.assertEqual(new.posted, [])
        self.assertIn("Primary.jpg", state["items"]["movie:tmdb=862"]["art"])  # Not overwritten meanwhile


class SettingsJellyfin:
    """Jellyfin as the repository's settings see it: CSS, user views, libraries, plugins."""

    def __init__(self, css="", excludes=(), views=("Music", "Playlists"), lyrics=(), plugins=("LrcLib Lyrics",)):
        self.branding = {"CustomCss": css, "SplashscreenEnabled": False}
        self.config = {"MyMediaExcludes": list(excludes), "PlayDefaultAudioTrack": True}
        self.views = {name: f"view-{name}" for name in views}
        self.options = {"LyricFetcherOrder": list(lyrics), "EnableRealtimeMonitor": True}
        self.plugins = list(plugins)
        self.music = {}  # Item id -> music album or track
        self.locations = ["/media/listen"]
        self.webhook = {"ServerUrl": "", "GenericOptions": [{"WebhookName": "Theirs", "WebhookUri": "http://x/"}],
                        "DiscordOptions": []}
        self.calls = []

    def request(self, method, path, params=None, body=None, content_type="application/json", raw=False):
        params = params or {}
        if method == "POST":
            self.calls.append(path)
        if path == "/System/Configuration/branding":
            if method == "POST":
                self.branding = body
            return self.branding
        if path == "/UserViews":
            return {"Items": [{"Name": n, "Id": i} for n, i in self.views.items()
                              if i not in self.config["MyMediaExcludes"]]}
        if path == "/Users/Configuration":
            assert params.get("userId") == "user"
            self.config = body
            return None
        if path == "/Library/VirtualFolders":
            return [{"Name": "Music", "ItemId": "music", "CollectionType": "music", "LibraryOptions": self.options,
                     "Locations": self.locations}]
        if method == "GET" and path == "/Items":
            assert params["includeItemTypes"] in ("MusicAlbum,Audio", "Audio", "MusicAlbum") and params["userId"] == "user"
            types = params["includeItemTypes"].split(",")
            return {"Items": [dict(i) for i in self.music.values() if i["Type"] in types]}
        if path.startswith("/Items/"):
            if method == "GET":
                return {**self.music[path.split("/")[2]], "Genres": ["Rap"]}
            self.music[path.split("/")[2]] = body
            return None
        if path == "/Library/VirtualFolders/LibraryOptions":
            assert body["Id"] == "music"
            self.options = body["LibraryOptions"]
            return None
        if path == "/Plugins":
            return [{"Name": n, "Id": f"id-{n}", "Status": "Active"} if isinstance(n, str)
                    else {"Name": n[0], "Id": f"id-{n[0]}", "Status": n[1]} for n in self.plugins]
        if path == "/Plugins/id-Webhook/Configuration":
            if method == "POST":
                self.webhook = body
            return self.webhook
        if path == "/Packages":
            return [{"name": "LrcLib Lyrics", "guid": "g", "versions": [{"version": "5.0.0.0", "repositoryUrl": "r"}]}]
        if path.startswith("/Packages/Installed/"):
            self.installed = (path, params)
            self.plugins.append(("LrcLib Lyrics", "Restart"))
            return None
        raise AssertionError(f"unexpected call {method} {path}")

    def get(self, path, **params):
        return self.request("GET", path, params)

    def post(self, path, body=None, **params):
        return self.request("POST", path, params, body)


class RepositorySettingsTests(unittest.TestCase):
    """config/app/Jellyfin/settings/: put back whenever Jellyfin's differ."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.settings = self.root / "settings"
        self.settings.mkdir()
        (self.settings / "custom.css").write_text("/* hide */\n.x { display: none; }\n")
        (self.settings / "settings.toml").write_text(
            'plugins = ["LrcLib Lyrics"]\n[user]\nhidden_libraries = ["Playlists"]\n'
            '[library.Music]\nLyricFetcherOrder = ["LrcLib Lyrics"]\n')
        for patch in (mock.patch.object(mirror, "SETTINGS_DIR", self.settings),
                      mock.patch.object(mirror, "LOCAL_DIR", self.root / "mirror")):
            patch.start()
            self.addCleanup(patch.stop)

    def apply(self, jellyfin, known=None):
        apply = mirror.Pass.__new__(mirror.Pass)
        apply.api, apply.user, apply.known = jellyfin, "user", known if known is not None else {}
        restarted = apply.apply_settings(mirror.read_settings(), {"Id": "user", "Configuration": jellyfin.config})
        return apply.known, restarted

    def test_settings_that_differ_are_put_back_and_the_rest_is_kept(self):
        jellyfin = SettingsJellyfin(css=".old {}")
        self.apply(jellyfin)
        self.assertEqual(jellyfin.branding, {"CustomCss": "/* hide */\n.x { display: none; }", "SplashscreenEnabled": False})
        self.assertEqual(jellyfin.config, {"MyMediaExcludes": ["view-Playlists"], "PlayDefaultAudioTrack": True})
        self.assertEqual(jellyfin.options, {"LyricFetcherOrder": ["LrcLib Lyrics"], "EnableRealtimeMonitor": True})

    def test_settings_already_right_change_nothing(self):
        jellyfin = SettingsJellyfin(css="/* hide */\n.x { display: none; }", lyrics=["LrcLib Lyrics"])
        known, _ = self.apply(jellyfin)
        jellyfin.calls.clear()
        self.apply(jellyfin, known)  # The hidden view is no longer listed
        self.assertEqual(jellyfin.calls, [])

    def test_a_library_taken_off_the_list_shows_again_and_one_hidden_by_hand_stays_hidden(self):
        jellyfin = SettingsJellyfin(excludes=["view-Music"], views=("Music", "Playlists", "Movies"))
        known, _ = self.apply(jellyfin)
        (self.settings / "settings.toml").write_text('[user]\nhidden_libraries = ["Movies"]\n')
        self.apply(jellyfin, known)
        self.assertEqual(jellyfin.config["MyMediaExcludes"], ["view-Music", "view-Movies"])

    def test_music_s_album_artist_is_its_artist_folder_and_locked(self):
        (self.settings / "settings.toml").write_text("[music]\nalbum_artist_from_folder = true\n")
        jellyfin = SettingsJellyfin()
        jellyfin.music = {
            "album": {"Id": "album", "Type": "MusicAlbum", "Path": "/media/listen/Lil Peep/castles",
                      "AlbumArtists": [{"Name": "Lil Peep"}, {"Name": "Lil Tracy"}]},
            "single": {"Id": "single", "Type": "Audio", "Path": "/media/listen/Lil Peep/Singles/01 - a.flac",
                       "AlbumArtists": [{"Name": "Antwon"}], "Artists": ["Antwon", "Lil Peep"]},
            "right": {"Id": "right", "Type": "Audio", "Path": "/media/listen/Gojira/Fortitude/01 - b.m4a",
                      "AlbumArtists": [{"Name": "Gojira"}]},
            "elsewhere": {"Id": "elsewhere", "Type": "Audio", "Path": "/other/x.flac", "AlbumArtists": []},
        }
        self.apply(jellyfin)
        for jid in ("album", "single"):
            self.assertEqual(jellyfin.music[jid]["AlbumArtists"], [{"Name": "Lil Peep"}])
            self.assertTrue(jellyfin.music[jid]["LockData"])
            self.assertEqual(jellyfin.music[jid]["Genres"], ["Rap"])  # The rest of the item sent back as it was
        self.assertEqual(jellyfin.music["single"]["Artists"], ["Antwon", "Lil Peep"])
        self.assertNotIn("LockData", jellyfin.music["right"])
        self.assertEqual(jellyfin.music["elsewhere"]["AlbumArtists"], [])
        jellyfin.calls.clear()
        self.apply(jellyfin)
        self.assertEqual(jellyfin.calls, [])

    def test_music_s_album_name_is_its_folder_s_and_locked(self):
        (self.settings / "settings.toml").write_text("[music]\nalbum_name_from_folder = true\n")
        jellyfin = SettingsJellyfin()
        jellyfin.music = {
            "singles": {"Id": "singles", "Type": "MusicAlbum", "Name": "4 Gold Chains",
                        "Path": "/media/listen/Lil Peep/Singles"},
            "japan": {"Id": "japan", "Type": "MusicAlbum", "Name": "Reanimation (Japan)",
                      "Path": "/media/listen/Linkin Park/Reanimation"},
            "right": {"Id": "right", "Type": "MusicAlbum", "Name": "Fortitude", "Path": "/media/listen/Gojira/Fortitude"},
            "elsewhere": {"Id": "elsewhere", "Type": "MusicAlbum", "Name": "X", "Path": "/other/Y"},
            "track": {"Id": "track", "Type": "Audio", "Name": "4 Gold Chains", "Path": "/media/listen/Lil Peep/Singles/a.flac"},
        }
        self.apply(jellyfin)
        self.assertEqual([jellyfin.music[j]["Name"] for j in ("singles", "japan")], ["Singles", "Reanimation"])
        self.assertTrue(jellyfin.music["singles"]["LockData"])
        self.assertEqual(jellyfin.music["singles"]["Genres"], ["Rap"])  # The rest sent back as it was
        self.assertNotIn("LockData", jellyfin.music["right"])
        self.assertEqual((jellyfin.music["elsewhere"]["Name"], jellyfin.music["track"]["Name"]), ("X", "4 Gold Chains"))
        jellyfin.calls.clear()
        self.apply(jellyfin)
        self.assertEqual(jellyfin.calls, [])

    def test_a_missing_plugin_is_installed_then_jellyfin_restarts_once_it_has_it(self):
        jellyfin = SettingsJellyfin(plugins=())
        with mock.patch.object(mirror.subprocess, "run") as run:
            self.assertFalse(self.apply(jellyfin)[1])
            self.assertEqual(jellyfin.installed, ("/Packages/Installed/LrcLib%20Lyrics",
                                                  {"assemblyGuid": "g", "version": "5.0.0.0", "repositoryUrl": "r"}))
            run.assert_not_called()  # Still downloading
            self.assertTrue(self.apply(jellyfin)[1])  # Downloaded: waiting for the restart
            run.assert_called_once_with(["systemctl", "--user", "restart", "jellyfin.service"], check=False)
            self.assertFalse(self.apply(jellyfin)[1])  # At most one restart an hour
            run.assert_called_once()

    @mock.patch.object(mirror.subprocess, "run")  # The restart for a plugin installed: not this machine's Jellyfin
    def test_the_webhook_plugin_is_installed_and_tells_the_mirror_of_jellyfin_s_changes(self, _run):
        jellyfin = SettingsJellyfin(plugins=("Webhook",))
        self.apply(jellyfin)
        theirs, ours, speed = jellyfin.webhook["GenericOptions"]
        self.assertEqual(theirs, {"WebhookName": "Theirs", "WebhookUri": "http://x/"})  # Another's, kept
        self.assertEqual((ours["WebhookUri"], ours["NotificationTypes"], ours["SendAllProperties"], ours["EnableSongs"]),
                         (f"http://127.0.0.1:{mirror.WEBHOOK_PORT}/", mirror.WEBHOOK_TYPES, True, True))
        # qBittorrent's speeds hear of each playback, music's too
        self.assertEqual((speed["WebhookName"], speed["WebhookUri"], speed["NotificationTypes"],
                          speed["SendAllProperties"], speed["EnableSongs"]),
                         (mirror.PLAYBACK_WEBHOOK[0], f"http://127.0.0.1:{mirror.PLAYBACK_WEBHOOK[1]}/",
                          ["PlaybackStart", "PlaybackProgress", "PlaybackStop"], True, True))
        self.assertEqual(jellyfin.webhook["DiscordOptions"], [])  # The rest of its settings as they were
        jellyfin.calls.clear()
        self.apply(jellyfin)
        self.assertEqual(jellyfin.calls, [])
        # The mirror's entry alone (set up before the second one came): the second added, the first not twice
        jellyfin.webhook["GenericOptions"] = [theirs, ours]
        self.apply(jellyfin)
        self.assertEqual(jellyfin.webhook["GenericOptions"], [theirs, ours, speed])
        # Not installed: it is, before anything else is asked of it
        jellyfin = SettingsJellyfin(plugins=())
        with mock.patch.object(mirror, "log") as log:
            self.apply(jellyfin)
        self.assertIn(mock.call("The plugin %s is not in Jellyfin's catalog", "Webhook"), log.warning.call_args_list)

    def test_the_settings_in_the_repository_are_valid_and_installed(self):
        for name in ("custom.css", "settings.toml"):
            (self.settings / name).write_text((PROJECT_ROOT / "config/app/Jellyfin/settings" / name).read_text())
        settings = mirror.read_settings()
        self.assertTrue(settings["music"]["album_name_from_folder"])
        self.assertEqual(settings["css"].count("{"), settings["css"].count("}"))
        with fake_build() as build:
            app_services.setup_jellyfin("max")
            for name in ("custom.css", "settings.toml"):
                self.assertEqual(build.read(f"/usr/local/lib/x86-64-setup/jellyfin/{name}"),
                                 (PROJECT_ROOT / "config/app/Jellyfin/settings" / name).read_text())


class WatchTests(unittest.TestCase):
    """What wakes the mirror's run loop: nothing on a timer but a daily pass."""

    def test_changes_are_passed_on_once_they_have_settled(self):
        watch = mirror.Watch()
        def burst():
            for reason in ("UserDataSaved a", "UserDataSaved b", "PlaybackStop c"):
                watch.wake(reason)
                time.sleep(0.02)
        threading.Thread(target=burst).start()
        self.assertEqual(watch.wait(timeout=5, settle=0.2), ["UserDataSaved a", "UserDataSaved b", "PlaybackStop c"])

    def test_nothing_happening_means_a_daily_pass_and_an_item_added_one_more_later(self):
        watch = mirror.Watch()
        self.assertEqual(watch.wait(timeout=0.05), ["daily"])
        with mock.patch.object(mirror, "FOLLOW_UP", 0.1):
            watch.wake("ItemAdded Fortitude")
            self.assertEqual(watch.wait(timeout=5, settle=0.01), ["ItemAdded Fortitude"])
            self.assertEqual(watch.wait(timeout=5, settle=0.01), ["follow-up"])
        self.assertEqual(watch.wait(timeout=0.05), ["daily"])

    def test_a_playback_s_progress_wakes_nothing_its_stop_and_a_watched_mark_do(self):
        self.assertIsNone(mirror.webhook_wakes({"NotificationType": "UserDataSaved", "SaveReason": "PlaybackProgress"}))
        self.assertEqual(mirror.webhook_wakes({"NotificationType": "UserDataSaved", "SaveReason": "TogglePlayed",
                                               "Name": "Pilot"}), "UserDataSaved Pilot")
        self.assertEqual(mirror.webhook_wakes({"NotificationType": "PlaybackStop"}), "PlaybackStop")
        self.assertIsNone(mirror.webhook_wakes({}))

    def test_jellyfin_s_posts_wake_it(self):
        watch = mirror.Watch()
        server = watch.serve_webhook(port=0)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        for payload in ({"NotificationType": "UserDataSaved", "SaveReason": "PlaybackProgress"},
                        {"NotificationType": "ItemAdded", "Name": "Meteora"}):
            request = urllib.request.Request(url, json.dumps(payload).encode(), {"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=5) as response:
                self.assertEqual(response.status, 204)
        self.assertEqual(watch.wait(timeout=5, settle=0.05), ["ItemAdded Meteora"])

    def test_jellyfin_s_journal_wakes_it_when_a_task_is_done_or_it_has_started(self):
        watch = mirror.Watch()
        lines = ("[INF] Emby.Server.Implementations.ScheduledTasks.TaskManager: Scan Media Library Completed after 0 minute(s)\n"
                 "[INF] Jellyfin.Server.Startup: Storage path checked\n"
                 "[INF] Main: Startup complete 0:00:03.59\n")
        watch.follow_journal(["printf", lines])
        self.assertEqual(watch.wait(timeout=5, settle=0.2),
                         ["TaskManager: Scan Media Library Completed after", "Main: Startup complete"])

    def test_files_changed_in_the_watched_folders_wake_it_not_those_being_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder, other = Path(tmp) / "config", Path(tmp) / "other"
            folder.mkdir()
            other.mkdir()
            watch = mirror.Watch()
            watch.watch_files([folder, Path(tmp) / "art/missing/key"])  # Not there yet: its nearest parent
            self.assertEqual(sorted(watch.watched.values()), [Path(tmp), folder])
            watch.follow_files()
            (folder / ".branding.xml.tmp").write_text("x")
            (other / "unwatched.xml").write_text("x")
            (folder / "branding.xml").write_text("<css/>")
            reasons = watch.wait(timeout=5, settle=0.2)
            self.assertEqual(reasons, [f"file {folder}/branding.xml"])
            # The mirror's own file, as it left it: no change; changed by another (Proton Drive), a change
            (folder / "state.json").write_text("mine")
            watch.wait(timeout=5, settle=0.2)
            (folder / "state.json").write_text("theirs")
            watch.note_own([folder / "state.json"])
            (folder / "state.json").write_text("theirs")  # Written again as it was: the mirror's
            self.assertEqual(watch.wait(timeout=0.5, settle=0.2), ["daily"])
            (folder / "state.json").write_text("from another machine")
            self.assertEqual(watch.wait(timeout=5, settle=0.2), [f"file {folder}/state.json"])
            watch.watch_files([other])
            self.assertEqual(list(watch.watched.values()), [other])

    def test_files_arriving_in_the_music_libraries_have_them_scanned_however_busy_the_downloads(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(mirror, "MUSIC_DELAY", 0.2), mock.patch.object(mirror, "MUSIC_EVERY", 1.0):
            music = Path(tmp) / "listen"
            (music / "Artist").mkdir(parents=True)
            watch = mirror.Watch()
            watch.watch_music([music])
            watch.follow_music()
            (music / "Artist" / ".proton-drive-tmp-1").write_text("x")  # Being written: not there yet
            self.assertEqual(watch.wait(timeout=0.4, settle=0.01), ["daily"])
            album = music / "Artist" / "2016 | Album"  # A folder made later is watched too
            album.mkdir()
            time.sleep(0.1)
            (album / "1. Artist - Song.flac").write_text("x")
            start = time.monotonic()
            self.assertEqual(watch.wait(timeout=5, settle=0.01), ["music"])
            self.assertGreaterEqual(time.monotonic() - start, 0.05)  # MUSIC_DELAY after the folder came
            # Files keep coming: the next scan waits for MUSIC_EVERY, not for a pause
            start = time.monotonic()
            for n in range(2, 5):
                (album / f"{n}. Artist - Song.flac").write_text("x")
                time.sleep(0.05)
            self.assertEqual(watch.wait(timeout=5, settle=0.01), ["music"])
            self.assertGreaterEqual(time.monotonic() - start, 0.7)
            # A renamed album is still watched, under its new name
            renamed = album.rename(music / "Artist" / "2016 | Album (Explicit)")
            self.assertEqual(watch.wait(timeout=5, settle=0.01), ["music"])
            time.sleep(0.1)
            self.assertIn(renamed, watch.music_watched.values())
            # The library's .ignore changed: what Jellyfin has, too
            time.sleep(1.0)
            (music / ".ignore.new").write_text("# x\n.ignore\n")
            (music / ".ignore.new").rename(music / ".ignore")
            self.assertEqual(watch.wait(timeout=5, settle=0.01), ["music"])
            watch.watch_music([])
            self.assertEqual(watch.music_watched, {})

    def test_a_music_scan_is_asked_of_the_music_libraries_only(self):
        api = mock.Mock()
        api.get.return_value = [{"Name": "Music", "CollectionType": "music", "ItemId": "m1"},
                                {"Name": "Movies", "CollectionType": "movies", "ItemId": "v1"}]
        mirror.scan_music(api)
        api.post.assert_called_once_with("/Items/m1/Refresh", {}, recursive="true", metadataRefreshMode="Default",
                                         imageRefreshMode="Default", replaceAllMetadata="false",
                                         replaceAllImages="false")

class MirrorKeyTests(unittest.TestCase):
    def test_an_entry_is_found_by_any_of_its_ids_or_its_path(self):
        index = mirror.Index({"movie:tmdb=862": {"type": "Movie", "ids": {"Tmdb": "862", "Imdb": "tt0114709"},
                                                 "path": "Movies/Toy Story.mkv"}})

        self.assertEqual(index.resolve(["movie:imdb=tt0114709"]), ["movie:tmdb=862"])
        self.assertEqual(index.resolve(["path:Movies/Toy Story.mkv"]), ["movie:tmdb=862"])

    def test_collection_members_not_in_the_library_are_kept(self):
        self.assertEqual(mirror.merge_members(["a", "b", "gone"], ["a"], {"a", "b"}), ["a", "gone"])


class ServerUrlTests(unittest.TestCase):
    def _url(self, network: str | None) -> str:
        with tempfile.TemporaryDirectory() as config:
            if network is not None:
                (Path(config) / "network.xml").write_text(network)
            with mock.patch.object(mirror, "CONFIG_DIR", Path(config)):
                return mirror.server_url()

    def test_the_base_url_is_part_of_every_request(self):
        # Set for the public proxy's secret path: without it Jellyfin redirects
        network = '<?xml version="1.0"?>\n<NetworkConfiguration><BaseUrl>/s3cret</BaseUrl></NetworkConfiguration>'
        self.assertEqual(self._url(network), "http://127.0.0.1:8096/s3cret")

    def test_no_base_url(self):
        self.assertEqual(self._url("<NetworkConfiguration><BaseUrl /></NetworkConfiguration>"), "http://127.0.0.1:8096")
        self.assertEqual(self._url(None), "http://127.0.0.1:8096")


class JellyfinMirrorSetupTests(unittest.TestCase):
    def test_the_mirror_is_installed_and_runs_with_jellyfin(self):
        with fake_build() as build:
            app_services.setup_jellyfin("max")

            script = build.path("/usr/local/bin/x86-64-setup-jellyfin-mirror")
            self.assertEqual(script.read_text(), (PROJECT_ROOT / "config/app/Jellyfin/jellyfin_mirror.py").read_text())
            self.assertTrue(script.stat().st_mode & 0o111)
            unit = build.home() / ".config/systemd/user/jellyfin-mirror.service"
            self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-jellyfin-mirror run", unit.read_text())
            self.assertIn("PartOf=jellyfin.service", unit.read_text())
            link = build.home() / ".config/systemd/user/jellyfin.service.wants/jellyfin-mirror.service"
            self.assertEqual(str(link.readlink()), "../jellyfin-mirror.service")
            # Starting Jellyfin must not start Proton Drive (before the login).
            self.assertNotIn("\nBindsTo=", unit.read_text())
            self.assertIn("\nRequisite=x86-64-setup-proton-drive-ready.service\n", unit.read_text())
            ready = "x86-64-setup-proton-drive-ready.service.wants/jellyfin-mirror.service"
            link = build.home() / ".config/systemd/user" / ready
            self.assertEqual(str(link.readlink()), "../jellyfin-mirror.service")

    def test_the_launcher_prepares_jellyfin_before_starting_it(self):
        launcher = (PROJECT_ROOT / "config/app/Jellyfin/Jellyfin.sh").read_text()

        self.assertLess(launcher.index("x86-64-setup-jellyfin-mirror prepare"), launcher.index("exec podman run"))


if __name__ == "__main__":
    unittest.main()


class PrepareTests(unittest.TestCase):
    """A fresh Jellyfin gets its settings from the mirror; its login comes back only with its database."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.mirror_dir = root / "mirror"
        (self.mirror_dir / "config").mkdir(parents=True)
        (self.mirror_dir / "config/system.xml").write_text(
            "<S><IsStartupWizardCompleted>true</IsStartupWizardCompleted></S>")
        self.config = root / "config"
        self.data = root / "data"
        self.database = self.data / "data/jellyfin.db"
        for patch in (mock.patch.object(mirror, "CONFIG_DIR", self.config),
                      mock.patch.object(mirror, "DATA_DIR", self.data),
                      mock.patch.object(mirror, "DATABASE", self.database),
                      mock.patch.object(mirror, "LOCAL_DIR", root / "local"),
                      mock.patch.object(mirror, "mirror_dir", lambda: self.mirror_dir)):
            patch.start()
            self.addCleanup(patch.stop)

    def database_with(self, users: int) -> None:
        import sqlite3
        self.database.parent.mkdir(parents=True)
        db = sqlite3.connect(self.database)
        db.execute("create table Users (Id text)")
        db.execute("create table ApiKeys (DateCreated, DateLastActivity, Name, AccessToken)")
        db.executemany("insert into Users values (?)", [(str(n),) for n in range(users)])
        db.commit()
        db.close()

    def wizard_done(self) -> bool:
        return "<IsStartupWizardCompleted>true<" in (self.config / "system.xml").read_text()

    def test_without_a_database_the_wizard_runs_to_create_the_login(self):
        mirror.prepare()
        self.assertFalse(self.wizard_done())

    def test_a_database_that_came_back_with_a_login_skips_the_wizard(self):
        self.database_with(users=1)
        mirror.prepare()
        self.assertTrue(self.wizard_done())

    def test_a_database_without_a_user_still_runs_the_wizard(self):
        self.database_with(users=0)
        mirror.prepare()
        self.assertFalse(self.wizard_done())

