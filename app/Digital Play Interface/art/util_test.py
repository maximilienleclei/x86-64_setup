"""SteamGridDB lookups: what's asked, and what isn't asked twice."""

import pytest
import requests

from art import util


class _Response:
    def __init__(self, status=200, data=None, content=b""):
        self.status_code, self._data, self.content = status, data, content

    def json(self):
        return {"success": True, "data": self._data or []}


@pytest.fixture
def api(tmp_path, monkeypatch):
    """A fake SteamGridDB: `answers` maps a URL's ending to its response; `asked` lists the URLs."""
    answers, asked = {}, []

    def get(url, **kwargs):
        asked.append(url)
        answer = next((a for end, a in answers.items() if url.endswith(end)), _Response(404))
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(util, "_ART_CONFIG", {t: (api_name, tmp_path / t, ext)
                                              for t, (api_name, _, ext) in util._ART_CONFIG.items()})
    monkeypatch.setattr(util, "_ensure_dirs", lambda: [(tmp_path / t).mkdir(exist_ok=True) for t in util.ART_TYPES])
    monkeypatch.setattr(util, "_not_found", set())
    monkeypatch.setattr(util, "get_alias", lambda normalized_title: None)
    return answers, asked


def test_search_url_is_quoted():
    assert util.search_url("Pokémon Red / Blue").endswith("/autocomplete/Pok%C3%A9mon%20Red%20%2F%20Blue")
    assert util.search_url("Who's That?").endswith("/autocomplete/Who%27s%20That%3F")


def test_art_is_downloaded_once(api):
    answers, asked = api
    answers.update({"/autocomplete/Game": _Response(data=[{"id": 5}]),
                    "/heroes/game/5": _Response(data=[{"url": "https://cdn/hero.jpg"}]),
                    "/hero.jpg": _Response(content=b"jpeg")})
    path = util.fetch_art("hero", "Game", "game")
    assert path.read_bytes() == b"jpeg"
    assert util.fetch_art("hero", "Game", "game") == path
    assert len(asked) == 3


def test_missing_art_is_not_asked_for_again(api):
    answers, asked = api
    assert util.fetch_art("logo", "Game", "game") is None
    assert util.fetch_art("logo", "Game", "game") is None
    assert len(asked) == 1


def test_no_answer_is_asked_again(api):
    """Network down or rate limited: that's not "there is none"."""
    answers, asked = api
    answers["/autocomplete/Game"] = requests.ConnectionError()
    assert util.fetch_art("logo", "Game", "game") is None
    answers["/autocomplete/Game"] = _Response(429)
    assert util.fetch_art("logo", "Game", "game") is None
    assert len(asked) == 2 and not util._not_found
