from __future__ import annotations

import pytest

from tech_connector.game_engine.assets.motion_matching_service import select_pose_search_vector


def test_pose_search_vector_uses_weighted_squared_distance() -> None:
    decision = select_pose_search_vector(
        [[0.0, 5.0], [2.0, 0.0], [1.0, 1.0]],
        [0.0, 0.0],
        [3.0, 0.1],
    )
    assert decision.pose_index == 0
    assert decision.cost == pytest.approx(0.25)


def test_pose_search_vector_has_deterministic_lowest_index_ties() -> None:
    decision = select_pose_search_vector([[1.0], [-1.0]], [0.0], [1.0])
    assert decision.pose_index == 0


@pytest.mark.parametrize(
    "poses, query, weights",
    [([], [0.0], [1.0]), ([[0.0]], [], []), ([[0.0]], [0.0], [1.0, 2.0])],
)
def test_pose_search_vector_rejects_invalid_corpora(poses, query, weights) -> None:
    with pytest.raises(ValueError):
        select_pose_search_vector(poses, query, weights)
