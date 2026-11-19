import json

from library.fetch.utils import save_games, title_key


def _save(tmp_path, games, existing=None):
    out = tmp_path / "src.json"
    if existing is not None:
        out.write_text(json.dumps(existing))
    save_games(games, out, min_games=1, min_ratio=0)
    return {g["title"]: g for g in json.loads(out.read_text())}


def test_title_key_ignores_case_and_trademarks():
    assert title_key("Life is Strange") == title_key("Life Is Strange")
    assert title_key("Stellar Blade™") == title_key("Stellar Blade")


def test_rank_history_survives_case_change(tmp_path):
    old = [{"title": "Life is Strange", "curr_rank": 59, "prev_rank": 60}]
    res = _save(tmp_path, [{"title": "Life Is Strange", "rank": 67}], old)
    assert res == {"Life Is Strange": {"title": "Life Is Strange", "curr_rank": 67, "prev_rank": 59}}


def test_dropped_and_new_games(tmp_path):
    old = [{"title": "Old", "curr_rank": 3, "prev_rank": 3}]
    res = _save(tmp_path, [{"title": "New", "rank": 1}], old)
    assert res["Old"]["curr_rank"] == -1 and res["Old"]["prev_rank"] == 3
    assert res["New"]["prev_rank"] == 1


def test_case_duplicate_prefers_live_entry(tmp_path):
    old = [
        {"title": "Life Is Strange", "curr_rank": 67, "prev_rank": 67},
        {"title": "Life is Strange", "curr_rank": -1, "prev_rank": 59},
    ]
    res = _save(tmp_path, [{"title": "Life Is Strange", "rank": 66}], old)
    assert list(res) == ["Life Is Strange"] and res["Life Is Strange"]["prev_rank"] == 67
