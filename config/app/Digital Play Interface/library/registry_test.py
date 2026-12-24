from library.registry import Game, Ranking


def _game():
    return Game(
        id=1,
        title="G",
        normalized_title="g",
        rankings=[
            Ranking("a", 5, 7),
            Ranking("b", 12, 12),
            Ranking("c", -1, 3),  # dropped out of source c
        ],
    )


def test_dropped_source_not_counted():
    g = _game()
    assert g.source_ids == {"a", "b"}
    assert g.source_count == 2


def test_dropped_source_still_in_rankings_for_table():
    g = _game()
    assert {r.source for r in g.rankings} == {"a", "b", "c"}
    assert g.get_ranking("c").curr_rank == -1


def test_best_rank_ignores_dropped():
    g = _game()
    assert g.best_rank == 5
    only_dropped = Game(id=2, title="H", normalized_title="h", rankings=[Ranking("c", -1, 3)])
    assert only_dropped.best_rank == 9999 and only_dropped.source_count == 0


# --- games.tsv -> games, merge.json -> ranks ---

from library.registry import build_games


def _row(name, date="2000-01-01", system="Windows"):
    return {"Game": name, "Date": date, "System": system}


def _entry(display, rank=1, source="s"):
    return {"display_title": display, "collections": [{"source": source, "curr_rank": rank, "prev_rank": None}]}


def test_only_listed_games_with_tsv_names_and_merge_identity():
    merged = {"doom": _entry("Doom"), "unlisted": _entry("Unlisted")}
    [g] = build_games([_row("DOOM")], merged, {})
    assert (g.normalized_title, g.title, g.name, g.source_count) == ("doom", "Doom", "DOOM", 1)


def test_unmatched_game_has_no_ranks():
    [g] = build_games([_row("Brand New Game")], {}, {})
    assert (g.normalized_title, g.title, g.name, g.rankings) == ("brand new game", "Brand New Game", "Brand New Game", [])


def test_punctuation_insensitive_match():
    [g] = build_games([_row("Worms W.M.D")], {"worms wmd": _entry("Worms WMD")}, {})
    assert g.normalized_title == "worms wmd" and g.source_count == 1


def test_merge_followed_for_single_game_but_not_collections():
    merged = {"cave story": _entry("Cave Story"), "halo: mcc": _entry("Halo: MCC")}
    merges = {"cave story+": "cave story", "halo 3": "halo: mcc", "halo: reach": "halo: mcc"}
    cave, halo3, reach = build_games([_row("Cave Story+"), _row("Halo 3"), _row("Halo: Reach")], merged, merges)
    assert cave.normalized_title == "cave story" and cave.source_count == 1
    assert (halo3.normalized_title, halo3.source_count) == ("halo 3", 0)
    assert (reach.normalized_title, reach.source_count) == ("halo: reach", 0)


def test_same_name_twice_ranks_go_to_the_year_named_in_merge_entry():
    merged = {"god of war 2018": _entry("God of War (2018)")}
    merges = {"god of war": "god of war 2018"}
    old, new = build_games([_row("God of War", "2005-03-22"), _row("God of War", "2018-04-20")], merged, merges)
    assert (old.normalized_title, old.source_count) == ("god of war", 0)
    assert (new.normalized_title, new.source_count) == ("god of war 2018", 1)
    assert old.name == new.name == "God of War"


def test_same_name_twice_without_year_hint_first_gets_ranks():
    merged = {"doom": _entry("Doom")}
    first, second = build_games([_row("DOOM", "1993-12-10"), _row("DOOM", "2016-05-13")], merged, {})
    assert (first.normalized_title, first.source_count) == ("doom", 1)
    assert (second.normalized_title, second.title, second.source_count) == ("doom 2016", "DOOM (2016)", 0)


def test_save_name_is_the_tsv_name_with_the_year_only_when_shared():
    """Save backup folders are named after games.tsv (colons kept)."""
    doom, doom_2016, clair = build_games(
        [_row("DOOM", "1993-12-10"), _row("DOOM", "2016-05-13"), _row("Clair Obscur: Expedition 33", "2025-04-24")],
        {"doom": _entry("Doom")}, {})
    assert (doom.save_name, doom_2016.save_name) == ("DOOM (1993)", "DOOM (2016)")
    assert clair.save_name == "Clair Obscur: Expedition 33"


def test_year_suffixed_entry_matches_row_of_that_year():
    merged = {"star wars: battlefront 2": _entry("Star Wars: Battlefront II (2017)"),
              "star wars: battlefront 2 2005": _entry("Star Wars: Battlefront II (2005)")}
    old, new = build_games([_row("STAR WARS Battlefront II", "2005-11-01"),
                            _row("STAR WARS Battlefront II", "2017-11-17")], merged, {})
    assert old.normalized_title == "star wars: battlefront 2 2005"
    assert new.normalized_title == "star wars: battlefront 2"


def test_same_name_twice_steam_id_of_launch_config_decides():
    merged = {"doom": _entry("Doom")}
    rows = [dict(_row("DOOM", "1993-12-10"), Source="Steam (2280)"),
            dict(_row("DOOM", "2016-05-13"), Source="Steam (379720)")]
    old, new = build_games(rows, merged, {}, steam_ids={"doom": 379720})
    assert (new.normalized_title, new.source_count) == ("doom", 1)
    assert (old.normalized_title, old.source_count) == ("doom 1993", 0)


def test_collection_ranks_go_to_members_better_rank_wins():
    from library.registry import apply_collections
    merged = {"halo: mcc": {"display_title": "Halo: MCC", "collections": [
        {"source": "a", "curr_rank": 10, "prev_rank": 12}, {"source": "b", "curr_rank": 50, "prev_rank": 50}]},
        "halo 3": _entry("Halo 3", rank=20, source="b")}
    halo3, reach = build_games([_row("Halo 3"), _row("Halo: Reach")], merged, {})
    apply_collections([halo3, reach], merged, {"halo: mcc": ["Halo 3", "Halo: Reach", "Halo 4"]})
    assert {r.source: r.curr_rank for r in halo3.rankings} == {"a": 10, "b": 20}
    assert {r.source: r.curr_rank for r in reach.rankings} == {"a": 10, "b": 50}


def test_series_links_follow_latest_same_named_game_before_it():
    from library.registry import link_series
    rows = [_row("DOOM", "1993-12-10"), dict(_row("DOOM II", "1994-10-10"), Follows="DOOM"),
            _row("DOOM", "2016-05-13"), dict(_row("DOOM Eternal", "2020-03-20"), Follows="DOOM")]
    doom, doom2, doom16, eternal = build_games(rows, {}, {})
    link_series([doom, doom2, doom16, eternal])
    assert doom2.previous is doom and doom.next_titles == [doom2]
    assert eternal.previous is doom16 and doom16.next_titles == [eternal]
    assert doom.previous is None and eternal.next_titles == []


def test_each_game_of_the_list_has_one_next_title_at_most():
    """A series is one line: two games following the same one would hide the second from Next."""
    import paths
    from library.registry import _read_tsv, link_series
    games = build_games(_read_tsv(paths.GAMES_FILE), {}, {})
    link_series(games)
    branched = {f"{g.name} ({g.release_date})": [n.name for n in g.next_titles]
                for g in games if len(g.next_titles) > 1}
    assert not branched, branched


def test_steam_source():
    from library.registry import Game
    steam = Game(id=1, title="DOOM", normalized_title="doom", source="Steam (2280, account_b)")
    windows = Game(id=2, title="Rust", normalized_title="rust", source="Windows Steam (252490)")
    assert steam.steam_app_id == 2280 and steam.steam_account == "account_b" and not steam.windows_only
    assert windows.steam_app_id is None and windows.steam_account is None and windows.windows_only
    # Battle.net's run here, through OpenBattlenet (play/launchers.py)
    assert not Game(id=3, title="StarCraft", normalized_title="starcraft", source="Battle.net").windows_only


# --- sources.tsv -> each game's Source ---

from library.registry import add_sources


def _source(name, date, source):
    return {"Game": name, "Date": date, "Source": source}


def test_sources_go_by_name_and_date():
    rows = [_row("DOOM", "1993-12-10"), _row("DOOM", "2016-05-13")]
    old, new = add_sources(rows, [_source("DOOM", "2016-05-13", "Steam (1, me)"), _source("DOOM", "1993-12-10", "N/A")])
    assert (old["Source"], new["Source"]) == ("N/A", "Steam (1, me)")


def test_a_row_in_one_file_only_is_logged(caplog):
    [row] = add_sources([_row("New", "2020-01-01")], [_source("Old", "2019-01-01", "N/A")])
    assert row["Source"] == ""
    assert "New (2020-01-01) is in games.tsv, not" in caplog.text and "Old (2019-01-01) is in sources.tsv, not" in caplog.text


def test_without_sources_every_game_is_listed_and_nothing_logged(caplog):
    rows = add_sources([_row("DOOM")], [])
    [game] = build_games(rows, {}, {})
    assert (game.name, game.source, caplog.text) == ("DOOM", "", "")
