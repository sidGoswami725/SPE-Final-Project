"""Simulated Live: a 2026 match revealed one entry at a time, computed from revealed data only.

A simulation is a sequence of entries, the same entry shapes as the historical timeline
(`app.schemas.TimelineEntry`):

    positions 1..n1        first-innings deliveries (no target, no state, no probability)
    position  n1 + 1       innings break: the target is revealed here
    position  n1 + 2       chase start: state 0 and its model probability
    position  n1 + 2 + j   chase delivery j, up to the delivery that decides the chase

Position 0 is before the first ball (nothing revealed). `frame(match, k, ...)` describes the match after k
entries. It never looks at the future:

- Everything in a frame is computed from `revealed_view(match, k)`: a copy of the match cut after entry k,
  with the result fields blanked (no winner, margin or super overs) until the chase is decided. Future
  deliveries are not in the view, so they cannot reach a score, a feature or a prediction.
- Chase states come from `ipl_core.states.match_states` on that view; probabilities from the loaded bundle's
  `predict_proba`, one undecided state at a time when advancing. A decided state gets exactly 1.0 or 0.0
  (`app.replay.outcome_probability`) without a model call.
- The full match is used only to choose what the next entry is (a delivery, the break or the chase start),
  never to fill one in, and the total number of entries is never returned.

Each function here is pure: the same match and position always give the same frame.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from ipl_core.chase import walk_chase
from ipl_core.match import Delivery, Innings, Match
from ipl_core.splits import HOLDOUT
from ipl_core.states import MatchState, match_states

from app.matches import MatchStore
from app.replay import Step, outcome_probability
from app.schemas import ChaseStart, InningsBreak, StateFeatures, TimelineDelivery, innings_overs, overs

log = logging.getLogger("ipl_backend")

MATCH_ID = re.compile(r"\d{1,12}")   # the router's match-id pattern; other file names can never be requested

PRE_MATCH, FIRST_INNINGS, INNINGS_BREAK, CHASE, FINISHED = (
    "pre_match", "first_innings", "innings_break", "chase", "finished")


class Predictor(Protocol):
    version: str

    def predict_proba(self, rows) -> list[float]: ...


class PositionOutOfRange(ValueError):
    """A position beyond the end of the match (only possible if the data changed under a session)."""


# --------------------------------------------------------------------------------------------------
# The data: usable 2026 matches
# --------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class LiveStore:
    """The usable matches of the 2026 split, oldest first, and a checksum of their files.

    `checksum` is `sha256:` + SHA-256 over the sorted lines `<file name> <file sha256>\\n` of the served
    files (the method of `data/manifest.yaml`). Every replica must serve the same files, so every replica
    computes the same checksum, and a session started on one replica can continue on another.

    `final_positions` holds each match's last position, computed once here, so that requests never walk the
    whole match (the time a request takes must not depend on deliveries that are still hidden).

    Loading fails (and Simulated Live is disabled) if any numeric `<id>.json` file cannot be read, rather than
    serving an incomplete season. The season of an unreadable file is unknown, so in a directory shared with
    Historical Replay a corrupt file of any season disables Simulated Live; Historical Replay skips it as before.
    Files with non-numeric names can never be requested and are skipped with a warning.
    """
    directory: Path
    matches: dict[str, Match]
    checksum: str
    final_positions: dict[str, int]

    @classmethod
    def load(cls, directory: Path) -> LiveStore:
        store = MatchStore.load(directory, splits=(HOLDOUT,))   # ipl_core's usability rules: exclusions stay out
        unreadable = sorted(name for name, why in store.skipped.items()
                            if why.startswith("unreadable:") and MATCH_ID.fullmatch(name.removesuffix(".json")))
        if unreadable:
            raise ValueError(f"{len(unreadable)} unreadable match file(s) in {directory}: {', '.join(unreadable[:10])}")
        served = []
        for m in store.matches.values():
            if MATCH_ID.fullmatch(m.match_id):
                served.append(m)
            else:
                log.warning("simulated live: skipping %s.json: the match id is not numeric", m.match_id)
        matches = sorted(served, key=lambda m: (m.date, int(m.match_id)))
        lines = sorted(f"{m.match_id}.json {hashlib.sha256((Path(directory) / f'{m.match_id}.json').read_bytes()).hexdigest()}\n"
                       for m in matches)
        checksum = "sha256:" + hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()
        return cls(directory=Path(directory), matches={m.match_id: m for m in matches}, checksum=checksum,
                   final_positions={m.match_id: final_position(m) for m in matches})


# --------------------------------------------------------------------------------------------------
# What is known after k entries
# --------------------------------------------------------------------------------------------------

def _cut(innings: Innings, n: int) -> Innings:
    return replace(innings, deliveries=innings.deliveries[:n])


def _first_innings_length(match: Match) -> int:
    return len(match.innings[0].deliveries)


def final_position(match: Match) -> int:
    """The last position: the delivery that decides the chase. It walks the whole match, so the API computes
    it once at load (`LiveStore.final_positions`) and passes it in as `last`."""
    return _first_innings_length(match) + 2 + (len(match_states(match)) - 1)


def revealed_view(match: Match, k: int, last: int | None = None) -> Match:
    """The match as known after k entries: later deliveries removed, the result hidden until it is decided.

    In the first innings the chasing innings and the target are absent. From the innings break the target is
    known. The winner and margin are restored only when the revealed chase is decided.
    """
    if k < 0 or k > (final_position(match) if last is None else last):
        raise PositionOutOfRange(f"position {k} is outside this match")
    n1 = _first_innings_length(match)
    first, chase = match.innings[0], match.innings[1]
    hidden = dict(winner=None, win_by={}, eliminator=None, result_type="in_progress", super_overs=(),
                  warnings=(), problems=())
    if k <= n1:
        return replace(match, innings=(_cut(first, k),), target=None, target_overs=None, **hidden)
    revealed_chase = _cut(chase, max(0, k - n1 - 2))
    view = replace(match, innings=(first, revealed_chase), **hidden)
    if walk_chase(revealed_chase, match.target).points[-1].is_terminal:
        # decided by the revealed deliveries: the result is now public
        view = replace(view, winner=match.winner, win_by=dict(match.win_by), result_type=match.result_type)
    return view


# --------------------------------------------------------------------------------------------------
# Frames
# --------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Scoreboard:
    innings: int
    batting_team: str
    bowling_team: str
    runs: int
    wickets: int
    legal_balls: int
    overs: str


@dataclass(frozen=True)
class Result:
    outcome: str              # chase_won / chase_lost
    winner: str
    win_by: dict[str, int]


@dataclass(frozen=True)
class Frame:
    position: int
    status: str
    entries: tuple            # the revealed entries requested: all of them, or only the newest
    scoreboard: Scoreboard | None
    first_innings: Scoreboard | None   # once complete (from the innings break)
    target: int | None                  # from the innings break
    win_probability: float | None       # P(chasing team wins); from the chase start
    probability_source: str | None      # "model" or "terminal"
    result: Result | None               # only when finished
    model_calls: int                    # predict_proba calls made for this frame (for tests and logs)


def _innings_board(inn: Innings) -> Scoreboard:
    return Scoreboard(innings=inn.number, batting_team=inn.batting_team, bowling_team=inn.bowling_team,
                      runs=inn.runs, wickets=inn.wickets_fallen, legal_balls=inn.legal_balls,
                      overs=innings_overs(inn))


def _chase_board(s: MatchState, last: Delivery | None) -> Scoreboard:
    """The chase after state `s`; `last` is the chase delivery it follows (None at the chase start)."""
    return Scoreboard(innings=2, batting_team=s.batting_team, bowling_team=s.bowling_team, runs=s.runs,
                      wickets=s.wickets_fallen, legal_balls=s.legal_balls_bowled, overs=overs(last))


def _first_innings_entry(view: Match, i: int) -> TimelineDelivery:
    """Entry i (1-based) of the first innings, from the view's deliveries 1..i."""
    deliveries = view.innings[0].deliveries[:i]
    return TimelineDelivery.of(i, deliveries[-1], score=sum(d.runs_total for d in deliveries),
                               wickets=sum(d.dismissals for d in deliveries))


def _probabilities(states: list[MatchState], bundle: Predictor) -> tuple[list[float], int]:
    """Exact 1.0/0.0 for decided states; one predict_proba call for all undecided ones (if any)."""
    undecided = [s for s in states if not s.is_terminal]
    predicted = iter(bundle.predict_proba(undecided)) if undecided else iter(())
    probs = [outcome_probability(s.outcome) if s.is_terminal else next(predicted) for s in states]
    return probs, int(bool(undecided))


def frame(match: Match, k: int, bundle: Predictor, *, history: bool, last: int | None = None) -> Frame:
    """The match after k entries. `history=False` returns only entry k (advance); True returns all (state)."""
    view = revealed_view(match, k, last)
    n1 = _first_innings_length(match)
    if k == 0:
        return Frame(0, PRE_MATCH, (), None, None, None, None, None, None, 0)

    first = view.innings[0]
    entries: list = []
    if k <= n1:
        if history:
            entries = [_first_innings_entry(view, i) for i in range(1, k + 1)]
        else:
            entries = [_first_innings_entry(view, k)]
        return Frame(k, FIRST_INNINGS, tuple(entries), _innings_board(first), None, None, None, None, None, 0)

    first_board = _innings_board(first)
    if history:
        entries = [_first_innings_entry(view, i) for i in range(1, n1 + 1)]
    if history or k == n1 + 1:
        entries.append(InningsBreak(seq=n1 + 1, target=view.target))
    if k == n1 + 1:
        return Frame(k, INNINGS_BREAK, tuple(entries), first_board, first_board, view.target, None, None, None, 0)

    states = match_states(view)                       # state 0 .. state j, from revealed deliveries only
    current = states[-1]
    wanted = states if history else [current]
    probs, calls = _probabilities(wanted, bundle)
    by_seq = {d.seq: d for d in view.innings[1].deliveries}
    for s, p in zip(wanted, probs):
        seq = n1 + 2 + s.state_index
        if s.state_index == 0:
            entries.append(ChaseStart(seq=seq, score=s.runs, wickets=s.wickets_fallen, state=StateFeatures.of(s),
                                      win_probability=p))
        else:
            step = Step(state=s, delivery=by_seq[s.delivery_seq], win_probability=p)
            entries.append(TimelineDelivery.of(seq, step.delivery, score=s.runs, wickets=s.wickets_fallen, step=step))
    result = None
    if current.is_terminal:
        result = Result(outcome=current.outcome, winner=view.winner, win_by=dict(view.win_by))
    return Frame(k, FINISHED if current.is_terminal else CHASE, tuple(entries),
                 _chase_board(current, by_seq[current.delivery_seq] if current.delivery_seq is not None else None),
                 first_board, view.target, probs[-1], "terminal" if current.is_terminal else "model", result, calls)


def is_finished(match: Match, k: int, last: int | None = None) -> bool:
    """Whether the chase is decided after k entries, from the revealed deliveries."""
    view = revealed_view(match, k, last)
    return k > _first_innings_length(match) + 1 and match_states(view)[-1].is_terminal
