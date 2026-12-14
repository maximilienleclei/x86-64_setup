import time

from .block_scrollbar import COLUMNS, PIECES, TURNS, stack


def pieces(grid):
    """The pieces of a stack: its squares of one kind that touch (no two of a kind touch)."""
    seen, found = set(), []
    for r, row in enumerate(grid):
        for c, kind in enumerate(row):
            if (r, c) in seen:
                continue
            group, todo = [], [(r, c)]
            seen.add((r, c))
            while todo:
                rr, cc = todo.pop()
                group.append((rr, cc))
                for nr, nc in ((rr + 1, cc), (rr - 1, cc), (rr, cc + 1), (rr, cc - 1)):
                    if (0 <= nr < len(grid) and 0 <= nc < COLUMNS and (nr, nc) not in seen
                            and grid[nr][nc] == kind):
                        seen.add((nr, nc))
                        todo.append((nr, nc))
            top, left = min(g[0] for g in group), min(g[1] for g in group)
            found.append((kind, tuple(sorted((a - top, b - left) for a, b in group))))
    return found


def test_every_length_is_filled_with_whole_pieces():
    for rows in range(4, 101, 4):
        grid = stack(rows)
        assert len(grid) == rows and all(len(row) == COLUMNS for row in grid)
        for kind, shape in pieces(grid):
            assert shape in TURNS[kind]


def test_mixes_the_seven():
    assert {kind for row in stack(40) for kind in row} == set(PIECES)


def test_same_length_same_stack():
    assert stack(12) == stack(12)


def test_quick():
    start = time.perf_counter()
    for rows in range(104, 205, 4):
        stack(rows)
    assert (time.perf_counter() - start) / 26 < 0.02
