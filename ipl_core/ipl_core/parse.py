"""Parse Cricsheet JSON (format 1.x) into `ipl_core.match.Match` (docs/contracts.md, section 1).

    from ipl_core.parse import parse_match, load_match

    match = load_match("data/fixtures/cricsheet/1082591.json")   # match_id from the file name
    match = parse_match(cricsheet_dict, match_id="1082591")      # Cricsheet files carry no id inside

Structural problems with match-level metadata raise `CricsheetFormatError`. A delivery that cannot be
parsed does not raise: it is recorded in `Match.problems` and the match is excluded as
`incomplete_data`. Irregularities that do not exclude a match are recorded in `Match.warnings`.

Delivery numbering is derived from delivery order and extras: `ball_in_over` is the number of legal balls
already bowled in the over + 1 (so a wide or no-ball shares the number of the next legal ball), and
`legal_ball_number` counts legal balls through the innings. Overs are not assumed to contain six legal
balls. Cricsheet's own `actual_delivery` is kept on each delivery; a disagreement is a warning.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

from ipl_core.chase import CHASE_LOST, CHASE_WON, walk_chase
from ipl_core.match import (
    EXTRAS_KINDS,
    FULL_INNINGS_BALLS,
    FULL_INNINGS_OVERS,
    ILLEGAL_EXTRAS,
    Delivery,
    Innings,
    Match,
    Toss,
    Wicket,
)
from ipl_core.names import standard_team, standard_venue

# Exclusion reasons in the contract's table order; the first matching one is the primary reason.
EXCLUSION_REASONS = ("no_result", "tie", "dls_or_revised_target", "reduced_overs", "incomplete_data",
                     "outcome_disagreement")
_RESULT_TYPES = {None: "win", "tie": "tie", "no result": "no_result"}


class CricsheetFormatError(ValueError):
    """The match-level structure is not valid Cricsheet JSON 1.x."""


def load_match(path: str | Path) -> Match:
    """Read and parse one Cricsheet JSON file; its file name (without .json) is the match id."""
    path = Path(path)
    return parse_match(json.loads(path.read_text(encoding="utf-8")), match_id=path.stem)


def parse_match(data: Mapping[str, Any], match_id: str) -> Match:
    try:
        meta, info, raw_innings = data["meta"], data["info"], data["innings"]
        data_version = str(meta["data_version"])
        dates = tuple(date.fromisoformat(d) for d in info["dates"])
        teams_raw = tuple(info["teams"])
        venue_raw, season_label, outcome = info["venue"], str(info["season"]), info["outcome"]
        if not isinstance(outcome, Mapping) or not isinstance(raw_innings, list):
            raise TypeError("outcome must be an object and innings a list")
    except (KeyError, TypeError, ValueError) as exc:
        raise CricsheetFormatError(f"match {match_id}: missing or invalid match metadata ({exc!r})") from exc
    if not data_version.startswith("1."):
        raise CricsheetFormatError(f"match {match_id}: unsupported Cricsheet data_version {data_version}")
    if not dates or len(teams_raw) != 2 or not all(isinstance(t, str) for t in teams_raw):
        raise CricsheetFormatError(f"match {match_id}: expected match dates and exactly two teams")

    teams = (standard_team(teams_raw[0]), standard_team(teams_raw[1]))
    problems: list[str] = []
    warnings: list[str] = []

    regular_raw = [inn for inn in raw_innings if not inn.get("super_over")]
    super_raw = [inn for inn in raw_innings if inn.get("super_over")]
    if len(regular_raw) > 2:
        problems.append(f"{len(regular_raw)} regular innings")
    innings = tuple(_parse_innings(raw, n, teams, problems, warnings)
                    for n, raw in enumerate(regular_raw, start=1))
    super_overs = tuple(_parse_innings(raw, n, teams, problems, warnings)
                        for n, raw in enumerate(super_raw, start=len(regular_raw) + 1))

    result = outcome.get("result")
    if result not in _RESULT_TYPES:
        problems.append(f"unknown outcome result {result!r}")
    result_type = _RESULT_TYPES.get(result, str(result))
    winner = standard_team(outcome["winner"]) if "winner" in outcome else None
    if result_type == "win" and winner not in teams:
        problems.append(f"win without a valid winner ({outcome.get('winner')!r})")

    scheduled_overs = int(info.get("overs", FULL_INNINGS_OVERS))
    target = target_overs = None
    if len(innings) >= 2:
        chase = innings[1]
        target = chase.target_runs if chase.target_runs is not None else innings[0].runs + 1
        target_overs = chase.target_overs

    reasons = []
    if result_type == "no_result":
        reasons.append("no_result")
    if result_type == "tie":
        reasons.append("tie")
    if "method" in outcome:
        reasons.append("dls_or_revised_target")
    if scheduled_overs < FULL_INNINGS_OVERS or (target_overs is not None and target_overs < FULL_INNINGS_OVERS):
        reasons.append("reduced_overs")
    if len(innings) < 2 or problems:
        reasons.append("incomplete_data")
    if not reasons:
        # Outcome consistency: only for matches that pass every other rule, because the chase rules
        # assume a complete 20-over chase. An undecided chase (no terminal point) is not a disagreement.
        last = walk_chase(innings[1], target).points[-1]
        recorded = CHASE_WON if winner == innings[1].batting_team else CHASE_LOST
        if last.outcome is not None and last.outcome != recorded:
            reasons.append("outcome_disagreement")
            problems.append(
                f"outcome disagreement: chase rules give {last.outcome} after chase delivery {last.index} "
                f"({last.runs}/{last.wickets_fallen}, {last.legal_balls_bowled} legal balls, target {target}) "
                f"but the recorded winner is {winner}")

    toss = info.get("toss") or {}
    return Match(
        match_id=str(match_id),
        data_version=data_version,
        season=dates[0].year,
        season_label=season_label,
        dates=dates,
        venue=standard_venue(venue_raw),
        venue_raw=venue_raw,
        city=info.get("city"),
        teams=teams,
        teams_raw=teams_raw,
        toss=Toss(standard_team(toss["winner"]), toss.get("decision")) if "winner" in toss else None,
        result_type=result_type,
        winner=winner,
        win_by=dict(outcome.get("by", {})),
        method=outcome.get("method"),
        eliminator=standard_team(outcome["eliminator"]) if "eliminator" in outcome else None,
        scheduled_overs=scheduled_overs,
        target=target,
        target_overs=target_overs,
        excluded_reasons=tuple(reasons),
        problems=tuple(problems),
        warnings=tuple(warnings),
        innings=innings,
        super_overs=super_overs,
    )


def _parse_innings(raw: Mapping[str, Any], number: int, teams: tuple[str, str],
                   problems: list[str], warnings: list[str]) -> Innings:
    label = f"innings {number}"
    batting_raw = raw.get("team")
    batting = standard_team(batting_raw) if isinstance(batting_raw, str) else None
    if batting not in teams:
        problems.append(f"{label}: batting team {batting_raw!r} is not one of the match teams")
        bowling = None
    else:
        bowling = teams[1] if batting == teams[0] else teams[0]
    if "overs" not in raw:
        problems.append(f"{label}: no overs")

    target = raw.get("target") or {}
    try:
        miscounted = {int(over): int(v["balls"]) for over, v in (raw.get("miscounted_overs") or {}).items()}
    except (KeyError, TypeError, ValueError, AttributeError):
        problems.append(f"{label}: invalid miscounted_overs metadata")
        miscounted = {}
    absent_hurt = tuple(raw.get("absent_hurt") or ())
    if absent_hurt:
        warnings.append(f"{label}: absent hurt {', '.join(absent_hurt)}")

    deliveries: list[Delivery] = []
    seq = legal_in_innings = 0
    previous_over = -1
    for over in raw.get("overs", []):
        over_number = over.get("over")
        if not isinstance(over_number, int) or over_number <= previous_over:
            problems.append(f"{label}: over number {over_number!r} out of order")
            over_number = previous_over + 1
        previous_over = over_number
        legal_in_over = 0
        for d in over.get("deliveries", []):
            seq += 1
            try:
                fields = _delivery_fields(d)
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                problems.append(f"{label} delivery {seq}: {exc!r}")
                continue
            ball_in_over = legal_in_over + 1
            legal = not ILLEGAL_EXTRAS & fields["extras"].keys()
            if legal:
                legal_in_over += 1
                legal_in_innings += 1
            derived = f"{over_number}.{ball_in_over}"
            actual = d.get("actual_delivery")
            if actual is not None and actual != derived:
                warnings.append(f"{label} delivery {seq}: derived ball {derived} != actual_delivery {actual}")
            deliveries.append(Delivery(
                innings=number, seq=seq, over=over_number, ball_in_over=ball_in_over,
                legal_ball_number=legal_in_innings if legal else None, actual_delivery=actual,
                batting_team=batting, bowling_team=bowling, **fields))
        is_last_over = over is raw["overs"][-1]
        if legal_in_over > 6 or (legal_in_over < 6 and not is_last_over):
            recorded = "recorded" if over_number in miscounted else "not recorded"
            warnings.append(f"{label} over {over_number}: {legal_in_over} legal balls "
                            f"(umpire miscount {recorded} by Cricsheet)")
    if legal_in_innings > FULL_INNINGS_BALLS:
        warnings.append(f"{label}: {legal_in_innings} legal balls (more than {FULL_INNINGS_BALLS})")

    return Innings(
        number=number, batting_team=batting, bowling_team=bowling, batting_team_raw=batting_raw,
        is_super_over=bool(raw.get("super_over")),
        target_runs=target.get("runs"), target_overs=target.get("overs"),
        absent_hurt=absent_hurt, miscounted_overs=miscounted, deliveries=tuple(deliveries))


def _delivery_fields(d: Mapping[str, Any]) -> dict[str, Any]:
    """Validate one raw delivery and return the Delivery fields that come straight from it."""
    def count(value: Any, what: str) -> int:
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ValueError(f"{what} is not a non-negative integer: {value!r}")
        return value

    def name(value: Any, what: str) -> str:
        if not isinstance(value, str) or not value:
            raise ValueError(f"missing {what}")
        return value

    runs = d["runs"]
    runs_batter, runs_extras, runs_total = (count(runs[k], f"runs.{k}") for k in ("batter", "extras", "total"))
    if runs_batter + runs_extras != runs_total:
        raise ValueError(f"runs.batter + runs.extras != runs.total ({runs})")
    extras = {}
    for kind, value in d.get("extras", {}).items():
        if kind not in EXTRAS_KINDS:
            raise ValueError(f"unknown extras kind {kind!r}")
        extras[kind] = count(value, f"extras.{kind}")
    if sum(extras.values()) != runs_extras:
        raise ValueError(f"extras breakdown {extras} does not add up to runs.extras {runs_extras}")
    wickets = tuple(
        Wicket(kind=name(w.get("kind"), "wicket kind"), player_out=name(w.get("player_out"), "player_out"),
               fielders=tuple(f["name"] for f in w.get("fielders", []) if "name" in f))
        for w in d.get("wickets", []))
    return {
        "batter": name(d.get("batter"), "batter"), "non_striker": name(d.get("non_striker"), "non_striker"),
        "bowler": name(d.get("bowler"), "bowler"),
        "runs_batter": runs_batter, "runs_extras": runs_extras, "runs_total": runs_total,
        "extras": extras, "wickets": wickets,
    }
