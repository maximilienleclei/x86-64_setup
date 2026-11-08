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
