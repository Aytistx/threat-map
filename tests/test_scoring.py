from __future__ import annotations

import pytest

from threatmap.core.scoring import Score, disagreement, median_round_up, score


@pytest.mark.parametrize(
    ("levels", "expected"),
    [([2], 2), ([0, 3], 2), ([1, 2], 2), ([0, 1, 3], 1), ([0, 3, 3, 3], 3), ([0, 0, 1, 3], 1)],
)
def test_median_round_up(levels: list[int], expected: int) -> None:
    assert median_round_up(levels) == expected


def test_median_empty() -> None:
    with pytest.raises(ValueError):
        median_round_up([])


def test_score_no_sources() -> None:
    assert score([]) == Score(None, None, 0, 0)


def test_score_single_source_is_too_little_data() -> None:
    assert score([3, None]) == Score(consensus_level=None, max_level=3, alarmed=1, known=1)


def test_score_four_sources() -> None:
    assert score([3, 0, 3, 2]) == Score(consensus_level=3, max_level=3, alarmed=3, known=4)


def test_score_min_sources_override() -> None:
    assert score([1], min_sources=1).consensus_level == 1


@pytest.mark.parametrize(
    ("levels", "expected"),
    [([], None), ([3], None), ([3, None], None), ([0, 3], 3), ([1, 1, 2], 1), ([2, 2], 0)],
)
def test_disagreement(levels: list[int | None], expected: int | None) -> None:
    assert disagreement(levels) == expected
