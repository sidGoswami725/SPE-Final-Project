"""Simulated-live replay of a match's chase (second innings), one delivery at a time, kept in memory.

A replay is the list of ipl_core chase states (`ipl_core.states.match_states`): state 0 before the first
ball, then one state after every chase delivery (wides and no-balls included) up to the delivery that
decides the chase. Win probabilities come from the loaded bundle for undecided states and are exact for the
deciding state: 1.0 if the chasing team won, 0.0 if it lost. Every probability depends only on its own
state, so they are all computed in one model call when the replay starts; `advance` reveals them in order.

Replays are deterministic and held per match in process memory: one shared replay per match per process.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace

from ipl_core.chase import CHASE_WON
from ipl_core.match import Delivery, Match
from ipl_core.model import Bundle
from ipl_core.states import MatchState, match_states


class ReplayNotStarted(Exception):
    pass


class ReplayFinished(Exception):
    pass


@dataclass(frozen=True)
class Step:
    state: MatchState
    delivery: Delivery | None     # the chase delivery this state follows; None for state 0
    win_probability: float        # P(chasing team wins)


@dataclass(frozen=True)
class Replay:
    match: Match
    model_version: str
    steps: tuple[Step, ...]
    position: int = 0             # index into steps of the current state

    @property
    def current(self) -> Step:
        return self.steps[self.position]

    @property
    def history(self) -> tuple[Step, ...]:
        return self.steps[: self.position + 1]

    @property
    def completed(self) -> bool:
        return self.position == len(self.steps) - 1


def chase_steps(match: Match, bundle: Bundle) -> tuple[Step, ...]:
    """Every chase state of `match` with its delivery and win probability: one model call for the match.

    Shared by the step-by-step replay and the complete timeline (`GET .../replay`).
    """
    states = match_states(match)
    undecided = [s for s in states if not s.is_terminal]
    predicted = iter(bundle.predict_proba(undecided)) if undecided else iter(())
    deliveries = {d.seq: d for d in match.innings[1].deliveries}
    return tuple(
        Step(state=s,
             delivery=deliveries[s.delivery_seq] if s.delivery_seq is not None else None,
             win_probability=outcome_probability(s.outcome) if s.is_terminal else next(predicted))
        for s in states)


def build_replay(match: Match, bundle: Bundle) -> Replay:
    return Replay(match=match, model_version=bundle.version, steps=chase_steps(match, bundle))


def outcome_probability(outcome: str) -> float:
    """The exact probability of a decided chase: 1.0 if the chasing team won, 0.0 if it lost."""
    return 1.0 if outcome == CHASE_WON else 0.0


class ReplayRegistry:
    """The current replay of each match. Replays are immutable; the registry swaps them under a lock."""

    def __init__(self) -> None:
        self._replays: dict[str, Replay] = {}
        self._lock = threading.Lock()

    def start(self, replay: Replay) -> Replay:
        with self._lock:
            self._replays[replay.match.match_id] = replay
        return replay

    def get(self, match_id: str) -> Replay:
        with self._lock:
            replay = self._replays.get(match_id)
        if replay is None:
            raise ReplayNotStarted(match_id)
        return replay

    def advance(self, match_id: str) -> Replay:
        with self._lock:
            replay = self._replays.get(match_id)
            if replay is None:
                raise ReplayNotStarted(match_id)
            if replay.completed:
                raise ReplayFinished(match_id)
            replay = replace(replay, position=replay.position + 1)
            self._replays[match_id] = replay
        return replay
