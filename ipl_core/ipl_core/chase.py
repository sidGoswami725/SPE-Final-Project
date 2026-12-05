"""Chase progress and terminal rules (contract revision 6, amendments A7 and A8; approved 2026-12-02).

Internal module: M3 builds `MatchState` on top of it; features and `MatchState` are not implemented here.
`parse_match` uses `walk_chase` for the outcome-consistency check (`outcome_disagreement`).

`chase_progress(match)` walks the chase (second regular innings) and returns one `ChasePoint` per state:
index 0 before the first ball, then index j after the chase delivery with `Delivery.seq == j`. It stops at
the first terminal point. Recorded deliveries after that point are counted and reported, never used.

Absent-hurt rule (no temporal leakage): Cricsheet records absent-hurt batters for the whole innings and
gives no timestamp for the unavailability, so the declaration point is an inference: the earliest point
at which the absence is observable is the delivery on which the innings needs a batter who is not
available. With k absent-hurt batters, that is the delivery that brings recorded dismissals to 10 - k
(`Innings.all_out_at`). Only from that delivery on do the k batters count as lost. Earlier points do not
depend on the absent-hurt entry at all.
"""

from __future__ import annotations

from dataclasses import dataclass

from ipl_core.match import FULL_INNINGS_BALLS, WICKETS_PER_INNINGS, Innings, Match

CHASE_WON = "chase_won"
CHASE_LOST = "chase_lost"


@dataclass(frozen=True, slots=True)
class ChasePoint:
    index: int                  # 0 = before the first ball; j = after the chase delivery with seq j
    target: int
    runs: int
    legal_balls_bowled: int     # recorded legal balls so far (never clamped)
    wickets_fallen: int         # recorded dismissals so far
    declared_unavailable: int   # absent-hurt batters known to be unavailable at this point

    @property
    def effective_wickets_lost(self) -> int:
        return self.wickets_fallen + self.declared_unavailable

    @property
    def wickets_remaining(self) -> int:
        return WICKETS_PER_INNINGS - self.effective_wickets_lost

    @property
    def runs_remaining(self) -> int:
        return self.target - self.runs

    @property
    def balls_remaining(self) -> int:
        return FULL_INNINGS_BALLS - self.legal_balls_bowled

    @property
    def outcome(self) -> str | None:
        """Terminal outcome, checked in this order; None while the chase is undecided."""
        if self.runs_remaining <= 0:
            return CHASE_WON
        if self.wickets_remaining <= 0:
            return CHASE_LOST
        if self.legal_balls_bowled >= FULL_INNINGS_BALLS:
            return CHASE_LOST
        return None

    @property
    def is_terminal(self) -> bool:
        return self.outcome is not None


@dataclass(frozen=True, slots=True)
class ChaseProgress:
    points: tuple[ChasePoint, ...]
    deliveries_after_decided: int   # recorded chase deliveries after the first terminal point
    warnings: tuple[str, ...]


def chase_progress(match: Match) -> ChaseProgress:
    """Chase progress of a usable match. Excluded matches (including outcome disagreements) are refused."""
    if match.excluded_reason is not None:
        raise ValueError(f"match {match.match_id} is excluded ({match.excluded_reason})")
    return walk_chase(match.innings[1], match.target)


def walk_chase(chase: Innings, target: int) -> ChaseProgress:
    """Apply the chase rules to a chasing innings, whatever the match's exclusion status (audit use)."""
    absent = len(chase.absent_hurt)
    runs = legal = fallen = declared = 0
    points = [ChasePoint(0, target, 0, 0, 0, 0)]
    for d in chase.deliveries:
        if points[-1].is_terminal:
            break
        runs += d.runs_total
        legal += d.is_legal
        fallen += d.dismissals
        if absent and fallen >= chase.all_out_at:
            declared = absent  # the innings needed an unavailable batter on this delivery
        points.append(ChasePoint(d.seq, target, runs, legal, fallen, declared))

    after = len(chase.deliveries) - (len(points) - 1)
    warnings = []
    if after:
        warnings.append(f"{after} chase deliveries recorded after the chase was decided at point "
                        f"{points[-1].index}")
    if not points[-1].is_terminal:
        warnings.append("chase ends without a terminal point")
    return ChaseProgress(tuple(points), after, tuple(warnings))
