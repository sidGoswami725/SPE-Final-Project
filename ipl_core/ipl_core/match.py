"""Typed representation of a parsed Cricsheet IPL match (docs/contracts.md, section 1).

Instances are produced by `ipl_core.parse.parse_match` and are immutable. Dictionaries inside them
(`Delivery.extras`, `Innings.miscounted_overs`, `Match.win_by`) must be treated as read-only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

FULL_INNINGS_OVERS = 20
FULL_INNINGS_BALLS = 120
WICKETS_PER_INNINGS = 10

EXTRAS_KINDS = frozenset({"wides", "noballs", "byes", "legbyes", "penalty"})
# A delivery with a wide or a no-ball is illegal, whatever other extras it carries.
ILLEGAL_EXTRAS = frozenset({"wides", "noballs"})
# Wicket entries that are not dismissals and do not count as wickets fallen.
NOT_DISMISSALS = frozenset({"retired hurt", "retired not out"})


@dataclass(frozen=True, slots=True)
class Wicket:
    kind: str
    player_out: str
    fielders: tuple[str, ...] = ()

    @property
    def is_dismissal(self) -> bool:
        return self.kind not in NOT_DISMISSALS


@dataclass(frozen=True, slots=True)
class Delivery:
    innings: int                    # 1 or 2; super-over innings are numbered 3, 4, ...
    seq: int                        # 1-based position of the delivery within its innings
    over: int                       # 0-based (Cricsheet's `over`)
    ball_in_over: int               # legal balls already bowled in this over + 1
    legal_ball_number: int | None   # running count of legal balls in the innings; None if illegal
    actual_delivery: str | None     # Cricsheet's "<over>.<ball>", kept for auditing
    batting_team: str
    bowling_team: str
    batter: str
    non_striker: str
    bowler: str
    runs_batter: int
    runs_extras: int
    runs_total: int
    extras: dict[str, int]          # every extras category on this delivery and its runs; {} if none
    wickets: tuple[Wicket, ...]     # every wicket entry, including non-dismissals such as retired hurt

    @property
    def is_wide(self) -> bool:
        return "wides" in self.extras

    @property
    def is_no_ball(self) -> bool:
        return "noballs" in self.extras

    @property
    def is_legal(self) -> bool:
        return not ILLEGAL_EXTRAS & self.extras.keys()

    @property
    def dismissals(self) -> int:
        return sum(1 for w in self.wickets if w.is_dismissal)

    @property
    def is_wicket(self) -> bool:
        return self.dismissals > 0

    @property
    def wicket_kind(self) -> str | None:
        """Kind of the first dismissal on this delivery (None if no dismissal)."""
        return next((w.kind for w in self.wickets if w.is_dismissal), None)

    @property
    def player_out(self) -> str | None:
        """Player dismissed by the first dismissal on this delivery (None if no dismissal)."""
        return next((w.player_out for w in self.wickets if w.is_dismissal), None)


@dataclass(frozen=True, slots=True)
class Innings:
    number: int                     # 1, 2 for regular innings; 3, 4, ... for super overs
    batting_team: str               # standardised
    bowling_team: str               # standardised
    batting_team_raw: str
    is_super_over: bool
    target_runs: int | None         # Cricsheet `target.runs` (chasing innings only)
    target_overs: float | None      # Cricsheet `target.overs` (chasing innings only)
    absent_hurt: tuple[str, ...]    # batters who could not bat at all in this innings
    miscounted_overs: dict[int, int]  # over -> balls bowled, where Cricsheet records an umpire miscount
    deliveries: tuple[Delivery, ...]

    @property
    def runs(self) -> int:
        return sum(d.runs_total for d in self.deliveries)

    @property
    def wickets_fallen(self) -> int:
        """Actual dismissals recorded (never adjusted for absent-hurt batters)."""
        return sum(d.dismissals for d in self.deliveries)

    @property
    def legal_balls(self) -> int:
        return sum(1 for d in self.deliveries if d.is_legal)

    @property
    def all_out_at(self) -> int:
        """Dismissals that end the innings: 10, minus one for each absent-hurt batter."""
        return WICKETS_PER_INNINGS - len(self.absent_hurt)


@dataclass(frozen=True, slots=True)
class Toss:
    winner: str                     # standardised
    decision: str                   # "bat" or "field"


@dataclass(frozen=True, slots=True)
class Match:
    match_id: str                   # Cricsheet id (the file name without .json)
    data_version: str               # Cricsheet JSON format version, e.g. "1.3.0"
    season: int                     # year of the first match date
    season_label: str               # Cricsheet's raw label, e.g. "2007/08"
    dates: tuple[date, ...]
    venue: str                      # standardised
    venue_raw: str
    city: str | None
    teams: tuple[str, str]          # standardised, in Cricsheet order
    teams_raw: tuple[str, str]
    toss: Toss | None
    result_type: str                # "win", "tie" or "no_result"
    winner: str | None              # standardised; None unless result_type is "win"
    win_by: dict[str, int]          # e.g. {"runs": 35} or {"wickets": 6}; {} if none
    method: str | None              # e.g. "D/L" when a revised target was used
    eliminator: str | None          # standardised winner of a tie (e.g. by super over)
    scheduled_overs: int            # Cricsheet `info.overs` (20 if missing)
    target: int | None              # chase target; None without a second regular innings
    target_overs: float | None
    excluded_reasons: tuple[str, ...]  # every matching exclusion rule, in the contract's table order
    problems: tuple[str, ...]       # explanations for incomplete_data / outcome_disagreement
    warnings: tuple[str, ...]       # irregularities that do not exclude the match
    innings: tuple[Innings, ...]    # regular innings only (at most 2 in usable matches)
    super_overs: tuple[Innings, ...]

    @property
    def date(self) -> date:
        return self.dates[0]

    @property
    def excluded_reason(self) -> str | None:
        """Primary exclusion reason (first matching rule), or None if the match is usable."""
        return self.excluded_reasons[0] if self.excluded_reasons else None

    @property
    def deliveries(self) -> tuple[Delivery, ...]:
        """Deliveries of both regular innings in order (super overs excluded)."""
        return tuple(d for inn in self.innings for d in inn.deliveries)

    @property
    def chasing_team(self) -> str | None:
        return self.innings[1].batting_team if len(self.innings) >= 2 else None

    @property
    def defending_team(self) -> str | None:
        return self.innings[0].batting_team if len(self.innings) >= 2 else None
