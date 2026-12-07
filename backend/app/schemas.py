"""Pydantic response models and their construction from ipl_core objects."""

from __future__ import annotations

import datetime
from itertools import count
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

from ipl_core.labels import delivery_label
from ipl_core.match import FULL_INNINGS_BALLS, WICKETS_PER_INNINGS, Delivery, Innings, Match, Wicket
from ipl_core.states import MatchState

from app.predict import check_state
from app.replay import Replay, Step


def overs(last: Delivery | None) -> str:
    """Overs bowled in an innings after its latest delivery `last` (None before the first ball): "2.3".

    Read from the delivery's own Cricsheet position, not from a count of legal balls: completed overs come from
    `over`, and the legal balls bowled in the current over from `ball_in_over` (ipl_core: legal balls already
    bowled in this over + 1, so one less for a wide or no-ball). An over is complete after its sixth legal ball
    ("12.0"). A legal-ball total divided by six is wrong when an umpire miscounted an over: after a recorded
    7-ball over it reads one ball ahead ("12.1" at the end of the 12th over), after a 5-ball over one ball
    behind. Labels such as "11.7" for the seventh ball of an over stay as recorded; legal-ball counts and model
    features are unaffected.
    """
    if last is None:
        return "0.0"
    legal_in_over = last.ball_in_over if last.is_legal else last.ball_in_over - 1
    if legal_in_over >= 6:
        return f"{last.over + 1}.0"
    return f"{last.over}.{legal_in_over}"


def innings_overs(inn: Innings) -> str:
    """Overs bowled in an innings so far (all of it, or the part revealed)."""
    return overs(inn.deliveries[-1] if inn.deliveries else None)


class HealthResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    model_loaded: bool
    model_version: str | None
    feature_version: int
    model_error: str | None
    matches_loaded: int
    data_error: str | None


class MatchSummary(BaseModel):
    match_id: str
    date: datetime.date
    season: int
    teams: list[str]
    venue: str
    city: str | None
    winner: str | None
    win_by: dict[str, int]
    target: int
    chasing_team: str
    defending_team: str

    @classmethod
    def of(cls, m: Match) -> MatchSummary:
        return cls(match_id=m.match_id, date=m.date, season=m.season, teams=list(m.teams), venue=m.venue,
                   city=m.city, winner=m.winner, win_by=dict(m.win_by), target=m.target,
                   chasing_team=m.chasing_team, defending_team=m.defending_team)


class MatchList(BaseModel):
    count: int
    matches: list[MatchSummary]


class Toss(BaseModel):
    winner: str
    decision: str | None


class InningsSummary(BaseModel):
    number: int
    batting_team: str
    bowling_team: str
    runs: int
    wickets: int
    overs: str
    legal_balls: int
    deliveries: int
    extras: int
    target: int | None

    @classmethod
    def of(cls, inn: Innings, target: int | None) -> InningsSummary:
        return cls(number=inn.number, batting_team=inn.batting_team, bowling_team=inn.bowling_team,
                   runs=inn.runs, wickets=inn.wickets_fallen, overs=innings_overs(inn),
                   legal_balls=inn.legal_balls, deliveries=len(inn.deliveries),
                   extras=sum(d.runs_extras for d in inn.deliveries), target=target)


class MatchDetail(MatchSummary):
    dates: list[datetime.date]
    season_label: str
    toss: Toss | None
    result: str
    innings: list[InningsSummary]

    @classmethod
    def of(cls, m: Match) -> MatchDetail:
        return cls(**MatchSummary.of(m).model_dump(), dates=list(m.dates), season_label=m.season_label,
                   toss=Toss(winner=m.toss.winner, decision=m.toss.decision) if m.toss else None,
                   result=m.result_type,
                   innings=[InningsSummary.of(inn, m.target if inn.number == 2 else None) for inn in m.innings])


class WicketEntry(BaseModel):
    """One Cricsheet wicket entry, including non-dismissals such as retired hurt."""
    kind: str
    player_out: str
    fielders: list[str]

    @classmethod
    def of(cls, w: Wicket) -> WicketEntry:
        return cls(kind=w.kind, player_out=w.player_out, fielders=list(w.fielders))


class DeliveryInfo(BaseModel):
    seq: int
    over: int
    ball_in_over: int
    legal_ball_number: int | None
    is_legal: bool
    event: str
    batter: str
    non_striker: str
    bowler: str
    runs_batter: int
    runs_extras: int
    runs_total: int
    extras: dict[str, int]
    is_wicket: bool
    wicket_kind: str | None       # first dismissal only; `wickets` lists every entry
    player_out: str | None
    wickets: list[WicketEntry]

    @classmethod
    def of(cls, d: Delivery) -> DeliveryInfo:
        return cls(seq=d.seq, over=d.over, ball_in_over=d.ball_in_over, legal_ball_number=d.legal_ball_number,
                   is_legal=d.is_legal, event=delivery_label(d), batter=d.batter, non_striker=d.non_striker,
                   bowler=d.bowler, runs_batter=d.runs_batter, runs_extras=d.runs_extras,
                   runs_total=d.runs_total, extras=dict(d.extras), is_wicket=d.is_wicket,
                   wicket_kind=d.wicket_kind, player_out=d.player_out,
                   wickets=[WicketEntry.of(w) for w in d.wickets])


class ReplayStep(BaseModel):
    state_index: int
    batting_team: str
    bowling_team: str
    score: int
    wickets: int
    overs: str
    legal_balls_bowled: int
    target: int
    runs_remaining: int
    balls_remaining: int
    wickets_remaining: int
    current_run_rate: float
    required_run_rate: float | None
    win_probability: float
    is_terminal: bool
    outcome: str | None
    delivery: DeliveryInfo | None

    @classmethod
    def of(cls, step: Step) -> ReplayStep:
        s = step.state
        return cls(state_index=s.state_index, batting_team=s.batting_team, bowling_team=s.bowling_team,
                   score=s.runs, wickets=s.wickets_fallen, overs=overs(step.delivery),
                   legal_balls_bowled=s.legal_balls_bowled, target=s.target, runs_remaining=s.runs_remaining,
                   balls_remaining=s.balls_remaining, wickets_remaining=s.wickets_remaining,
                   current_run_rate=s.current_run_rate, required_run_rate=s.required_run_rate,
                   win_probability=step.win_probability, is_terminal=s.is_terminal, outcome=s.outcome,
                   delivery=DeliveryInfo.of(step.delivery) if step.delivery else None)


class HistoryPoint(BaseModel):
    state_index: int
    overs: str
    score: int
    wickets: int
    event: str | None
    win_probability: float

    @classmethod
    def of(cls, step: Step) -> HistoryPoint:
        s = step.state
        return cls(state_index=s.state_index, overs=overs(step.delivery), score=s.runs,
                   wickets=s.wickets_fallen, event=delivery_label(step.delivery) if step.delivery else None,
                   win_probability=step.win_probability)


class ReplayResponse(BaseModel):
    match_id: str
    data_source: Literal["historical"] = "historical"
    model_version: str
    chasing_team: str
    defending_team: str
    target: int
    position: int            # 0 = before the first chase ball; n = after the n-th chase delivery
    total_steps: int         # states in this replay, state 0 included
    completed: bool
    current: ReplayStep

    @classmethod
    def of(cls, r: Replay, **extra) -> ReplayResponse:
        m = r.match
        return cls(match_id=m.match_id, model_version=r.model_version, chasing_team=m.chasing_team,
                   defending_team=m.defending_team, target=m.target, position=r.position,
                   total_steps=len(r.steps), completed=r.completed, current=ReplayStep.of(r.current), **extra)


class ReplayStateResponse(ReplayResponse):
    history: list[HistoryPoint]   # every state revealed so far, in delivery order

    @classmethod
    def of(cls, r: Replay) -> ReplayStateResponse:
        return super().of(r, history=[HistoryPoint.of(s) for s in r.history])


# --------------------------------------------------------------------------------------------------
# GET /version
# --------------------------------------------------------------------------------------------------

class VersionResponse(BaseModel):
    git_commit: str | None        # null when GIT_COMMIT is not set (e.g. local development)
    build_time: str | None        # null when BUILD_TIME is not set
    model_version: str | None     # the loaded bundle; null when no model is loaded
    feature_version: int          # the loaded bundle's; ipl_core's when no model is loaded


# --------------------------------------------------------------------------------------------------
# POST /api/predict
# --------------------------------------------------------------------------------------------------

class PredictRequest(BaseModel):
    """Exactly the nine FEATURE_COLUMNS, in order, with strict types: no coercion, no extra keys."""
    model_config = ConfigDict(strict=True, extra="forbid")

    runs_remaining: int
    balls_remaining: int = Field(le=FULL_INNINGS_BALLS)
    wickets_remaining: int = Field(ge=0, le=WICKETS_PER_INNINGS)
    current_run_rate: float = Field(ge=0, allow_inf_nan=False)
    required_run_rate: float | None = Field(ge=0, allow_inf_nan=False)   # required; null only once decided
    batting_team: str = Field(min_length=1, max_length=100)
    bowling_team: str = Field(min_length=1, max_length=100)
    venue: str = Field(min_length=1, max_length=200)
    season: int = Field(ge=2008, le=2100)

    _outcome: str | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _consistent(self) -> PredictRequest:
        self._outcome = check_state(self.runs_remaining, self.balls_remaining, self.wickets_remaining,
                                    self.required_run_rate)
        return self

    @property
    def outcome(self) -> str | None:
        """`chase_won` / `chase_lost` for a decided (terminal) state, None otherwise."""
        return self._outcome


class PredictResponse(BaseModel):
    win_probability: float
    model_version: str
    feature_version: int
    terminal: bool
    outcome: str | None


# --------------------------------------------------------------------------------------------------
# GET /api/matches/{match_id}/replay: the complete timeline (contract section 4)
# --------------------------------------------------------------------------------------------------

class DeliveryData(BaseModel):
    """Revision 6 structured delivery data, so the `event` label is for display only."""
    runs_batter: int
    runs_extras: int
    runs_total: int
    extras: dict[str, int]
    wickets: list[WicketEntry]    # every wicket entry on the delivery, in Cricsheet order

    @classmethod
    def of(cls, d: Delivery) -> DeliveryData:
        return cls(runs_batter=d.runs_batter, runs_extras=d.runs_extras, runs_total=d.runs_total,
                   extras=dict(d.extras), wickets=[WicketEntry.of(w) for w in d.wickets])


class StateFeatures(BaseModel):
    runs_remaining: int
    balls_remaining: int
    wickets_remaining: int
    current_run_rate: float
    required_run_rate: float | None

    @classmethod
    def of(cls, s: MatchState) -> StateFeatures:
        return cls(runs_remaining=s.runs_remaining, balls_remaining=s.balls_remaining,
                   wickets_remaining=s.wickets_remaining, current_run_rate=s.current_run_rate,
                   required_run_rate=s.required_run_rate)


class TimelineDelivery(BaseModel):
    seq: int                      # position in the timeline, from 1
    kind: Literal["delivery"] = "delivery"
    innings: int
    over: int
    ball_in_over: int
    legal_ball_number: int | None
    batting_team: str
    event: str
    batter: str
    bowler: str
    score: int                    # the batting side's runs after this delivery
    wickets: int                  # the batting side's wickets fallen after this delivery
    state: StateFeatures | None   # chase state after this delivery (deciding one included); null in innings 1
    win_probability: float | None # P(chasing team wins); null in the first innings
    outcome: str | None           # chase_won / chase_lost on the deciding delivery only
    delivery: DeliveryData

    @classmethod
    def of(cls, seq: int, d: Delivery, score: int, wickets: int, step: Step | None = None) -> TimelineDelivery:
        state = step.state if step else None
        return cls(seq=seq, innings=d.innings, over=d.over, ball_in_over=d.ball_in_over,
                   legal_ball_number=d.legal_ball_number, batting_team=d.batting_team, event=delivery_label(d),
                   batter=d.batter, bowler=d.bowler, score=score, wickets=wickets,
                   state=StateFeatures.of(state) if state else None,
                   win_probability=step.win_probability if step else None,
                   outcome=state.outcome if state else None, delivery=DeliveryData.of(d))


class InningsBreak(BaseModel):
    seq: int
    kind: Literal["innings_break"] = "innings_break"
    innings: None = None
    target: int
    state: None = None
    win_probability: None = None


class ChaseStart(BaseModel):
    seq: int
    kind: Literal["chase_start"] = "chase_start"
    innings: Literal[2] = 2
    score: int
    wickets: int
    state: StateFeatures
    win_probability: float


TimelineEntry = Annotated[TimelineDelivery | InningsBreak | ChaseStart, Field(discriminator="kind")]


class ReplayTimeline(BaseModel):
    match_id: str
    data_source: Literal["historical"] = "historical"
    model_version: str
    chasing_team: str
    defending_team: str
    target: int
    timeline: list[TimelineEntry]

    @classmethod
    def of(cls, match: Match, model_version: str, steps: tuple[Step, ...]) -> ReplayTimeline:
        """First-innings deliveries, the innings break, state 0, then every chase delivery with its state.

        `steps` are the chase states with their probabilities (replay.chase_steps): one per chase delivery
        up to the one that decides the chase, which is the last recorded chase delivery in every usable
        match.
        """
        seq = count(1)
        timeline: list = []
        runs = wickets = 0
        for d in match.innings[0].deliveries:
            runs += d.runs_total
            wickets += d.dismissals
            timeline.append(TimelineDelivery.of(next(seq), d, score=runs, wickets=wickets))
        timeline.append(InningsBreak(seq=next(seq), target=match.target))
        start, *chase = steps
        timeline.append(ChaseStart(seq=next(seq), score=start.state.runs, wickets=start.state.wickets_fallen,
                                   state=StateFeatures.of(start.state), win_probability=start.win_probability))
        for step in chase:
            timeline.append(TimelineDelivery.of(next(seq), step.delivery, score=step.state.runs,
                                                wickets=step.state.wickets_fallen, step=step))
        return cls(match_id=match.match_id, model_version=model_version, chasing_team=match.chasing_team,
                   defending_team=match.defending_team, target=match.target, timeline=timeline)
