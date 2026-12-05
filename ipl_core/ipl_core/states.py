"""Chase match states (docs/contracts.md section 1, revision 6).

`match_states(match)` returns state 0 (before the first chase ball) and one state after every chase
delivery, including wides and no-balls, up to and including the first terminal state. It is built on
the chase rules in `ipl_core.chase` and the feature formulas in `ipl_core.features`.

Labels: `label` is 1 if the chasing team won the match, 0 if not. For a usable match the terminal
outcome always agrees with the recorded winner (otherwise `parse_match` excludes it as
`outcome_disagreement`). A chase that ends without a terminal state is undecided under the chase
rules: its states get `label = None` and must not be used for training or evaluation.
"""

from __future__ import annotations

from dataclasses import dataclass

from ipl_core.chase import CHASE_WON, ChasePoint, chase_progress
from ipl_core.features import FEATURE_COLUMNS, current_run_rate, required_run_rate
from ipl_core.match import Match


@dataclass(frozen=True, slots=True)
class MatchState:
    match_id: str
    state_index: int                  # 0 = before the first chase ball; j = after chase delivery seq j
    delivery_seq: int | None          # `Delivery.seq` of the chase delivery it follows; None for state 0
    target: int                       # match metadata, not a model feature
    runs: int
    legal_balls_bowled: int           # recorded, never clamped
    wickets_fallen: int               # recorded dismissals
    declared_unavailable: int         # absent-hurt batters counted as unavailable at this state
    effective_wickets_lost: int
    # the nine model features, in FEATURE_COLUMNS order
    runs_remaining: int
    balls_remaining: int
    wickets_remaining: int
    current_run_rate: float
    required_run_rate: float | None   # None for terminal states only
    batting_team: str
    bowling_team: str
    venue: str
    season: int
    is_terminal: bool
    outcome: str | None               # chase_won / chase_lost on the terminal state, else None
    label: int | None                 # 1 if the chasing team won; None for an undecided chase

    def features(self) -> dict[str, int | float | str]:
        """The model input: the nine features in FEATURE_COLUMNS order. Refused for terminal states."""
        if self.is_terminal:
            raise ValueError(f"state {self.state_index} of match {self.match_id} is terminal "
                             f"({self.outcome}); terminal states are never passed to the model")
        return {name: getattr(self, name) for name in FEATURE_COLUMNS}


def match_states(match: Match) -> list[MatchState]:
    """All chase states of a usable match, in order. Excluded matches raise `ValueError`."""
    points = chase_progress(match).points
    final = points[-1].outcome
    label = None
    if final is not None:
        label = int(match.winner == match.chasing_team)
        if (final == CHASE_WON) != bool(label):   # unreachable for parse_match output (A8 safeguard)
            raise ValueError(f"match {match.match_id}: chase outcome {final} contradicts the recorded "
                             f"winner {match.winner}")
    return [_state(match, p, label) for p in points]


def _state(match: Match, p: ChasePoint, label: int | None) -> MatchState:
    return MatchState(
        match_id=match.match_id,
        state_index=p.index,
        delivery_seq=p.index or None,
        target=p.target,
        runs=p.runs,
        legal_balls_bowled=p.legal_balls_bowled,
        wickets_fallen=p.wickets_fallen,
        declared_unavailable=p.declared_unavailable,
        effective_wickets_lost=p.effective_wickets_lost,
        runs_remaining=p.runs_remaining,
        balls_remaining=p.balls_remaining,
        wickets_remaining=p.wickets_remaining,
        current_run_rate=current_run_rate(p.runs, p.legal_balls_bowled),
        required_run_rate=None if p.is_terminal else required_run_rate(p.runs_remaining, p.balls_remaining),
        batting_team=match.chasing_team,
        bowling_team=match.defending_team,
        venue=match.venue,
        season=match.season,
        is_terminal=p.is_terminal,
        outcome=p.outcome,
        label=label,
    )
