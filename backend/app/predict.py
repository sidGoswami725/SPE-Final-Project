"""`POST /api/predict`: the win probability of one chase state given as its nine FEATURE_COLUMNS values.

Terminal states never reach the model. Whether a state is terminal, and its outcome, are decided by
ipl_core's own chase rule (`ipl_core.chase.ChasePoint.outcome`). That rule depends only on
runs_remaining, wickets_remaining and balls_remaining, which are all features, so the outcome follows from
the request alone. The rule is checked in ipl_core's order:
- target reached → `chase_won`;
- else no wickets left → `chase_lost`;
- else no balls left → `chase_lost`.

One terminal case is not determinable: level scores (runs_remaining == 1) when the chase ends. That is a
tie, which the contract excludes from usable data. ipl_core would call it `chase_lost` only because ties
never reach it. Such a request is rejected (422) instead of being given a fabricated 0.0.
"""

from __future__ import annotations

import math

from ipl_core.chase import CHASE_LOST, ChasePoint
from ipl_core.features import required_run_rate
from ipl_core.match import FULL_INNINGS_BALLS, WICKETS_PER_INNINGS

# A client may round required_run_rate for display; anything further off contradicts the other features.
RRR_TOLERANCE = 0.01


def terminal_outcome(runs_remaining: int, balls_remaining: int, wickets_remaining: int) -> str | None:
    """`chase_won`, `chase_lost` or None (undecided), by ipl_core's chase rule."""
    point = ChasePoint(index=0, target=runs_remaining, runs=0,
                       legal_balls_bowled=FULL_INNINGS_BALLS - balls_remaining,
                       wickets_fallen=WICKETS_PER_INNINGS - wickets_remaining, declared_unavailable=0)
    return point.outcome


def check_state(runs_remaining: int, balls_remaining: int, wickets_remaining: int,
                rrr: float | None) -> str | None:
    """Validate the cross-feature consistency of a request. Returns the terminal outcome (None if undecided).

    Raises ValueError (a 422 response) for a tie, or for a required_run_rate that the other features
    contradict.
    """
    outcome = terminal_outcome(runs_remaining, balls_remaining, wickets_remaining)
    if outcome == CHASE_LOST and runs_remaining == 1:
        raise ValueError("level scores at the end of the chase are a tie: ties are excluded by the contract "
                         "and their outcome cannot be determined from the features")
    if outcome is None:
        expected = required_run_rate(runs_remaining, balls_remaining)
        if rrr is None:
            raise ValueError(f"required_run_rate is required for an undecided state (expected {expected})")
        if not math.isclose(rrr, expected, rel_tol=0, abs_tol=RRR_TOLERANCE):
            raise ValueError(f"required_run_rate {rrr} contradicts runs_remaining and balls_remaining "
                             f"(ipl_core gives {expected})")
    return outcome

