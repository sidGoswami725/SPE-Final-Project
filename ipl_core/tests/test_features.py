"""Feature definitions (contract section 1, "Match state features"), feature version 2."""

import math

import pytest

import ipl_core
from ipl_core.features import (CATEGORICAL_FEATURES, FEATURE_COLUMNS, FEATURE_VERSION, NUMERIC_FEATURES,
                               current_run_rate, required_run_rate)
from ipl_core.splits import HOLDOUT, SPLIT_SEASONS, SPLITS, TEST, TRAIN, VALIDATION, split_for_season


def test_feature_version_and_columns_are_exported_from_the_package():
    assert ipl_core.FEATURE_VERSION == FEATURE_VERSION == 2
    assert ipl_core.FEATURE_COLUMNS is FEATURE_COLUMNS


def test_exactly_the_nine_contract_features_in_order_and_target_is_not_one():
    assert FEATURE_COLUMNS == ("runs_remaining", "balls_remaining", "wickets_remaining", "current_run_rate",
                               "required_run_rate", "batting_team", "bowling_team", "venue", "season")
    assert "target" not in FEATURE_COLUMNS
    assert set(NUMERIC_FEATURES) | set(CATEGORICAL_FEATURES) == set(FEATURE_COLUMNS)
    assert not set(NUMERIC_FEATURES) & set(CATEGORICAL_FEATURES)


@pytest.mark.parametrize("runs, legal, expected", [
    (0, 0, 0.0),        # state 0
    (5, 0, 0.0),        # wides before the first legal ball
    (12, 6, 12.0),
    (7, 4, 10.5),
    (100, 121, 600 / 121),   # never clamped: a 7-ball over is used as recorded
])
def test_current_run_rate(runs, legal, expected):
    assert current_run_rate(runs, legal) == pytest.approx(expected, abs=0)


@pytest.mark.parametrize("remaining, balls, expected", [
    (200, 120, 10.0),
    (1, 1, 6.0),
    (37, 20, 11.1),
    (-3, 4, -4.5),      # formula only; such a state is terminal and never gets a rate
    (5, 0, None),
    (5, -1, None),
])
def test_required_run_rate(remaining, balls, expected):
    result = required_run_rate(remaining, balls)
    assert result == (expected if expected is None else pytest.approx(expected))
    assert result is None or math.isfinite(result)


@pytest.mark.parametrize("season, split", [
    (2008, TRAIN), (2015, TRAIN), (2022, TRAIN), (2023, VALIDATION), (2024, TEST), (2025, TEST), (2026, HOLDOUT),
])
def test_frozen_season_splits(season, split):
    assert split_for_season(season) == split


@pytest.mark.parametrize("season", [2007, 2027])
def test_seasons_outside_the_frozen_splits_are_refused(season):
    with pytest.raises(ValueError, match="outside the frozen splits"):
        split_for_season(season)


def test_split_ranges_are_contiguous_and_chronological():
    ranges = [SPLIT_SEASONS[s] for s in SPLITS]
    assert all(prev[1] + 1 == nxt[0] for prev, nxt in zip(ranges, ranges[1:]))
