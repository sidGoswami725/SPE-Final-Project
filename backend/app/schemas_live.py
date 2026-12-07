"""Response models of Simulated Live (`/api/simulated-live/...`).

These are separate from the Historical Replay models on purpose. `MatchSummary` and `MatchDetail` carry the
winner, the margin, the result and the target; none of that may appear before it happens. Every model here
forbids fields it does not list, so nothing can be added by accident. Timeline entries reuse the historical
entry shapes (`TimelineDelivery`, `InningsBreak`, `ChaseStart`), which describe one revealed moment only.

Deliberately absent everywhere: the winner, result and margin before the chase is decided, the target
before the innings break, future deliveries, and any total length (number of entries, deliveries or overs
still to come).
"""

from __future__ import annotations

import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas import TimelineEntry

Status = Literal["pre_match", "first_innings", "innings_break", "chase", "finished"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LiveMatch(Strict):
    """Pre-match facts only. Teams are sorted alphabetically, so the list does not reveal who batted first."""
    match_id: str
    date: datetime.date
    season: int
    venue: str
    city: str | None
    teams: list[str]


class LiveMatchList(Strict):
    data_source: Literal["simulated_live"] = "simulated_live"
    count: int
    model_version: str | None          # null when the model is not loaded
    dataset_checksum: str              # the same on every replica serving the same files
    matches: list[LiveMatch]


class LiveScoreboard(Strict):
    innings: int
    batting_team: str
    bowling_team: str
    runs: int
    wickets: int                       # recorded dismissals (retired hurt is not a wicket)
    legal_balls: int
    overs: str


class LiveResult(Strict):
    outcome: Literal["chase_won", "chase_lost"]
    winner: str
    win_by: dict[str, int]


class LiveSession(Strict):
    session_id: str
    match_id: str
    data_source: Literal["simulated_live"] = "simulated_live"
    model_version: str
    teams: list[str]                   # sorted, as in the match list
    position: int                      # entries revealed so far; 0 before the first ball
    status: Status
    cursor: str = Field(description="Signed cursor for the next request; opaque to clients")
    expires_at: datetime.datetime      # fixed when the session started
    scoreboard: LiveScoreboard | None  # the innings in progress (the first, until the chase starts)
    first_innings: LiveScoreboard | None   # from the innings break
    target: int | None                 # from the innings break
    win_probability: float | None      # P(chasing team wins), from the chase start
    probability_source: Literal["model", "terminal"] | None
    result: LiveResult | None          # only when finished


class LiveStepResponse(LiveSession):
    """Start (entry null) and advance (the single newly revealed entry)."""
    entry: TimelineEntry | None


class LiveStateResponse(LiveSession):
    """Every entry revealed so far, in order, for a page reload."""
    entries: list[TimelineEntry]


class AdvanceRequest(Strict):
    model_config = ConfigDict(extra="forbid", strict=True)
    cursor: str = Field(min_length=1, max_length=1024)
