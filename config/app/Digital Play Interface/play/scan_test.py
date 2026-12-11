from library.registry import Game
from play.scan import Matcher


def _g(key, name, system, date):
    return Game(id=0, title=name, normalized_title=key, name=name, system=system, release_date=date)


GAMES = [
    _g("sonic the hedgehog", "Sonic the Hedgehog", "Genesis Plus GX", "1991-06-21"),
    _g("sonic the hedgehog 1991", "Sonic the Hedgehog", "Gearsystem", "1991-10-25"),
    _g("doom 1993", "DOOM", "Windows", "1993-12-10"),
    _g("doom", "DOOM", "Windows", "2016-05-13"),
    _g("doom 2", "DOOM II", "Windows", "1994-10-10"),
    _g("final doom", "Final DOOM", "Windows", "1996-06-17"),
    _g("donkey kong", "Donkey Kong", "MAME", "1981-07-09"),
    _g("marvel vs capcom 2 new age of heroes", "Marvel vs. Capcom 2: New Age of Heroes", "Flycast", "2000-03-23"),
]


def test_same_name_told_apart_by_platform_folder():
    m = Matcher(GAMES)
    assert m.match("19881029 Mega Drive", "Sonic the Hedgehog") == "sonic the hedgehog"
    assert m.match("19851020 Sega Mark III", "Sonic the Hedgehog") == "sonic the hedgehog 1991"


def test_bundle_folder_picks_same_era_game():
    m = Matcher(GAMES)
    assert m.match_many("19851120 Windows", "DOOM, DOOM II, Final DOOM") == ["doom 1993", "doom 2", "final doom"]


def test_mame_romset_name():
    assert Matcher(GAMES).match("19711101 Arcade", "dkong") == "donkey kong"


def test_naomi_romset_name_in_the_dreamcast_folder():
    m = Matcher(GAMES)
    assert m.match("19981127 Sega Dreamcast", "mvsc2") == "marvel vs capcom 2 new age of heroes"
    assert m.match("19881029 Mega Drive", "mvsc2") is None  # Only where MAME's names are kept
