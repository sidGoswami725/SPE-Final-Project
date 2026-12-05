"""Model features of a chase state (docs/contracts.md section 1, "Match state features"; revision 6).

This is the only implementation of the feature formulas. Match states (`ipl_core.states`), dataset
generation, training, evaluation, replay and inference all use it; nothing else recomputes them.

Feature version 2 (revision 6): `wickets_remaining` = 10 - effective wickets lost (absent-hurt batters
count once the innings needs them). Names, order and the other definitions are unchanged from version 1.
"""

from __future__ import annotations

FEATURE_VERSION = 2

# Exactly these nine model inputs, in this order. `target` is match metadata, never a feature.
FEATURE_COLUMNS = (
    "runs_remaining",
    "balls_remaining",
    "wickets_remaining",
    "current_run_rate",
    "required_run_rate",
    "batting_team",
    "bowling_team",
    "venue",
    "season",
)
NUMERIC_FEATURES = FEATURE_COLUMNS[:5] + ("season",)
CATEGORICAL_FEATURES = ("batting_team", "bowling_team", "venue")

BALLS_PER_OVER = 6  # the run-rate unit (runs per 6 legal balls); overs themselves are not assumed to be 6 balls


def current_run_rate(runs: int, legal_balls_bowled: int) -> float:
    """Runs per over so far: runs / (legal balls / 6); 0.0 before the first legal ball."""
    if legal_balls_bowled <= 0:
        return 0.0
    return runs * BALLS_PER_OVER / legal_balls_bowled


def required_run_rate(runs_remaining: int, balls_remaining: int) -> float | None:
    """Runs per over still needed: runs_remaining / (balls_remaining / 6); None when no ball remains."""
    if balls_remaining <= 0:
        return None
    return runs_remaining * BALLS_PER_OVER / balls_remaining
