import importlib.util
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import step.nb_setup_app_services as app_services


MODULE_PATH = Path(__file__).parents[1] / "app/one_pace_metadata.py"
SPEC = importlib.util.spec_from_file_location("one_pace_metadata", MODULE_PATH)
assert SPEC and SPEC.loader
one_pace_metadata = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(one_pace_metadata)


def sample_metadata() -> dict:
    return {
        "lastUpdate": "2026-09-12T00:00:00.000Z",
        "title": "One Pace",
        "description": "A fan edit of One Piece.",
        "genre": ["Animation", "Action"],
        "mpaa": "TV-14",
        "customRating": "TV-14",
        "arcs": [
            {
                "arc": 16,
                "saga": "Skypiea",
                "title": "Skypiea",
                "description": "The Straw Hats explore the sky island.",
                "mangaChapters": "237 - 303",
                "animeEpisodes": "Ep.153-195",
                "episodes": [
                    {
                        "arc": 16,
                        "episode": 5,
                        "title": "Adventure on God's Island",
                        "description": "The crew enters Upper Yard.",
                        "mangaChapters": "245-246",
                        "animeEpisodes": "Ep.159-160",
                        "released": "2023-06-12T00:00:00.000Z",
                        "files": {
                            "standard": {
                                "CRC32": "FEA121C3",
                                "duration": 1399,
                            }
                        },
                    }
                ],
            }
        ],
    }


class OnePaceMetadataTests(unittest.TestCase):
    def test_episode_reference_supports_organized_and_crc_names(self) -> None:
        self.assertEqual(
            one_pace_metadata.parse_episode_reference(
                Path("One Pace S16E05.mkv")
            ),
            (16, 5, None),
        )
        self.assertEqual(
            one_pace_metadata.parse_episode_reference(
                Path("[One Pace][245-246] Skypiea 05 [1080p][FEA121C3].mkv")
            ),
            (None, None, "FEA121C3"),
        )

    def test_process_writes_only_present_episode_and_season_sidecars(self) -> None:
        metadata = sample_metadata()
        index = one_pace_metadata.build_episode_index(metadata)

        with TemporaryDirectory() as temporary:
            root = Path(temporary) / "One Pace"
            season = root / "Season 16"
            season.mkdir(parents=True)
            video = season / "One Pace S16E05.mkv"
            video.write_bytes(b"episode")
            state = {"version": 1, "files": {}}

            result = one_pace_metadata.process_video_file(
                video, metadata, index, state
            )

            self.assertEqual(result, "processed")
            episode_nfo = video.with_suffix(".nfo")
            season_nfo = season / "season.nfo"
            self.assertTrue(episode_nfo.is_file())
            self.assertTrue(season_nfo.is_file())
            self.assertFalse((root / "tvshow.nfo").exists())
            self.assertEqual(
                ET.parse(episode_nfo).getroot().findtext("title"),
                "[245-246] Adventure on God's Island",
            )
            self.assertEqual(
                ET.parse(episode_nfo).getroot().findtext("season"), "16"
            )
            self.assertEqual(
                ET.parse(episode_nfo).getroot().findtext("episode"), "5"
            )
            self.assertEqual(
                ET.parse(season_nfo).getroot().findtext("seasonnumber"), "16"
            )

            # A second pass with the same file does not rewrite anything.
            self.assertEqual(
                one_pace_metadata.process_video_file(
                    video, metadata, index, state
                ),
                "unchanged",
            )

    def test_existing_non_watcher_nfo_is_preserved(self) -> None:
        metadata = sample_metadata()
        index = one_pace_metadata.build_episode_index(metadata)

        with TemporaryDirectory() as temporary:
            season = Path(temporary) / "Season 16"
            season.mkdir(parents=True)
            video = season / "One Pace S16E05.mkv"
            video.write_bytes(b"episode")
            episode_nfo = video.with_suffix(".nfo")
            episode_nfo.write_text("<episodedetails><title>Custom</title></episodedetails>\n")
            state = {"version": 1, "files": {}}

            one_pace_metadata.process_video_file(video, metadata, index, state)

            self.assertEqual(
                episode_nfo.read_text(),
                "<episodedetails><title>Custom</title></episodedetails>\n",
            )

    def test_desktop_setup_installs_watcher_and_user_service(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "home/max"
            with (
                patch.object(
                    app_services,
                    "build_path",
                    side_effect=lambda path: root / path.lstrip("/"),
                ),
                patch.object(app_services, "user_home", return_value=home),
                patch.object(app_services, "chroot") as chroot,
            ):
                app_services._setup_one_pace_metadata("max", "desktop")

            watcher = root / "usr/local/libexec/arch-setup-one-pace-metadata.py"
            service = home / ".config/systemd/user/one-pace-metadata.service"
            wants = home / (
                ".config/systemd/user/default.target.wants/one-pace-metadata.service"
            )
            self.assertEqual(watcher.read_text(), MODULE_PATH.read_text())
            service_text = service.read_text()
            self.assertIn("ExecStart=/usr/bin/python3 /usr/local/libexec/arch-setup-one-pace-metadata.py", service_text)
            self.assertIn(
                "ONE_PACE_LIBRARY_ROOT=/home/max/mnt/SATA_HDD_8000GB/"
                "watch#content/animated_japanese_series/One Pace",
                service_text,
            )
            self.assertIn('Environment="ONE_PACE_SERIES_NAME=One Pace"', service_text)
            self.assertTrue(wants.is_symlink())
            self.assertEqual(wants.readlink(), Path("../one-pace-metadata.service"))
            self.assertTrue((home / "app/OnePaceMetadata").is_dir())
            chroot.assert_any_call("chown -R max:max /home/max/app/OnePaceMetadata")


if __name__ == "__main__":
    unittest.main()
