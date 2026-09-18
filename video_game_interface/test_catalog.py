from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from .catalog import COLUMNS, Game, load_games


class CatalogTests(unittest.TestCase):
    def test_loads_current_catalog_without_adding_fields(self) -> None:
        games = load_games(Path(__file__).with_name("list.tsv"))

        self.assertGreater(len(games), 0)
        self.assertEqual(games[0], Game("Spacewar!", "1962-04-01", "", ""))
        self.assertTrue(all(len(game.values()) == len(COLUMNS) for game in games))

    def test_rejects_unexpected_columns(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "list.tsv"
            path.write_text(
                "Game\tDate\tSteam ID\tSteam Size\tPath\n"
                "Example\t2000-01-01\t\t\tignored\n",
                encoding="utf-8",
            )

            with self.assertRaises(ValueError):
                load_games(path)

    def test_rejects_rows_with_the_wrong_width(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "list.tsv"
            path.write_text(
                "Game\tDate\tSteam ID\tSteam Size\n"
                "Example\t2000-01-01\t\n",
                encoding="utf-8",
            )

            with self.assertRaises(ValueError):
                load_games(path)


if __name__ == "__main__":
    unittest.main()
