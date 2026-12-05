"""Test helpers: fixture paths, lookups, and minimal synthetic Cricsheet JSON for edge cases.

Kept out of conftest.py so that `import` never picks up another suite's conftest module."""

import copy
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "data" / "fixtures" / "cricsheet"


def ball(runs=0, extras=None, wickets=None, actual=None, batter="Bat 1", bowler="Bowl 1"):
    extras = extras or {}
    extra_runs = sum(extras.values())
    d = {"batter": batter, "bowler": bowler, "non_striker": "Bat 2",
         "runs": {"batter": runs, "extras": extra_runs, "total": runs + extra_runs}}
    if actual is not None:
        d["actual_delivery"] = actual
    if extras:
        d["extras"] = dict(extras)
    if wickets:
        d["wickets"] = [{"kind": kind, "player_out": out} for kind, out in wickets]
    return d


def innings(team, overs, target=None, **extra):
    """overs: list of delivery lists, numbered 0, 1, ... in order."""
    inn = {"team": team, "overs": [{"over": i, "deliveries": ds} for i, ds in enumerate(overs)]}
    if target is not None:
        inn["target"] = target
    inn.update(extra)
    return inn


def match(innings_list, outcome=None, teams=("Team A", "Team B"), overs=20, venue="Ground X",
          dates=("2024-04-01",), season="2024", data_version="1.3.0"):
    info = {"dates": list(dates), "teams": list(teams), "venue": venue, "season": season,
            "outcome": outcome if outcome is not None else {"winner": teams[0], "by": {"runs": 1}},
            "toss": {"winner": teams[0], "decision": "bat"}}
    if overs is not None:
        info["overs"] = overs
    return {"meta": {"data_version": data_version}, "info": info, "innings": copy.deepcopy(innings_list)}


def simple_match(**kwargs):
    """Two regular innings of one over each; Team A scores 6, Team B chases 7 and makes 3."""
    first = innings("Team A", [[ball(1) for _ in range(6)]])
    second = innings("Team B", [[ball(0), ball(1), ball(0), ball(1), ball(0), ball(1)]],
                     target={"overs": 20, "runs": 7})
    return match([first, second], **kwargs)


def chase_match(chase_overs, target=200, absent_hurt=(), winner="Team A", **kwargs):
    """Team A sets `target - 1`; Team B chases with the given overs (lists of deliveries)."""
    first = innings("Team A", [[ball(target - 1)]])
    extra = {"absent_hurt": list(absent_hurt)} if absent_hurt else {}
    second = innings("Team B", chase_overs, target={"overs": 20, "runs": target}, **extra)
    return match([first, second], outcome={"winner": winner, "by": {"runs": 1}}, **kwargs)


def truncated(data, n):
    """The same match with only the first n chase deliveries recorded (what was known after delivery n)."""
    data = copy.deepcopy(data)
    kept, overs = 0, []
    for over in data["innings"][1]["overs"]:
        take = over["deliveries"][: max(0, n - kept)]
        kept += len(take)
        if take:
            overs.append({**over, "deliveries": take})
    data["innings"][1]["overs"] = overs
    return data


def at(match, innings: int, actual_delivery: str):
    """All deliveries of a regular innings with the given Cricsheet number ('<over>.<ball>').

    Several deliveries can share a number: wides and no-balls share it with the next legal ball.
    """
    return [d for d in match.innings[innings - 1].deliveries if d.actual_delivery == actual_delivery]
