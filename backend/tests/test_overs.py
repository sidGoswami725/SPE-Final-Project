"""Overs notation ("12.0") in every response that carries it, including irregular overs.

Seven served matches have an over that the umpires miscounted: four 7-ball overs (335994, 392198, 419155,
1136564) and three 5-ball overs (335987, 336015, 501202); three of them are tracked fixtures. Overs are read from
the latest delivery's Cricsheet position (`over`, `ball_in_over`), so the match overview, Historical Replay and
Simulated Live agree, while labels ("10.7"), legal-ball counts and model features stay exactly as recorded.
"""

from dataclasses import replace

import pytest

from api_support import FIXTURES, REPLAYABLE
from app.matches import MatchStore
from app.replay import chase_steps
from app.schemas import HistoryPoint, ReplayStep, innings_overs, overs
from app.simulation import final_position, frame
from ipl_core.match import Delivery


@pytest.fixture(scope="module")
def store():
    return MatchStore.load(FIXTURES)


def delivery(over: int, ball_in_over: int, extras: dict[str, int] | None = None) -> Delivery:
    return Delivery(innings=1, seq=1, over=over, ball_in_over=ball_in_over, legal_ball_number=None,
                    actual_delivery=None, batting_team="A", bowling_team="B", batter="x", non_striker="y",
                    bowler="z", runs_batter=0, runs_extras=sum((extras or {}).values()),
                    runs_total=sum((extras or {}).values()), extras=extras or {}, wickets=())


# ---- the notation ----

@pytest.mark.parametrize(("over", "ball", "extras", "expected"), [
    (0, 1, None, "0.1"),                 # first ball
    (2, 3, None, "2.3"),
    (2, 5, None, "2.5"),
    (2, 6, None, "3.0"),                 # sixth legal ball completes the over
    (10, 7, None, "11.0"),               # the seventh ball of a 7-ball over: still the end of the over
    (19, 6, None, "20.0"),               # end of a full innings
    (4, 1, {"wides": 1}, "4.0"),         # a wide before any legal ball of the over
    (4, 1, {"noballs": 1}, "4.0"),       # likewise a no-ball
    (4, 4, {"wides": 1}, "4.3"),         # wide after three legal balls: shares 4.4 with the next ball
    (4, 6, {"noballs": 1}, "4.5"),       # no-ball after five legal balls: the over is not complete
    (10, 7, {"wides": 1}, "11.0"),       # wide after six legal balls in an over that ran to seven
    (4, 3, {"legbyes": 1}, "4.3"),       # byes and leg-byes are legal balls
    (4, 3, {"byes": 4}, "4.3"),
])
def test_overs_after_a_delivery(over, ball, extras, expected):
    assert overs(delivery(over, ball, extras)) == expected


def test_no_delivery_yet_is_zero_overs():
    assert overs(None) == "0.0"


# ---- real irregular overs (tracked fixtures) ----

@pytest.mark.parametrize(("match_id", "innings", "expected_overs", "legal_balls"), [
    ("335994", 2, "12.0", 73),    # chase with a 7-ball 11th over: was "12.1"
    ("419155", 1, "20.0", 121),   # full innings with a 7-ball 19th over: was "20.1"
    ("336015", 2, "19.1", 114),   # chase with a 5-ball 15th over: was "19.0"
])
def test_overview_overs_with_an_irregular_over(client, match_id, innings, expected_overs, legal_balls):
    body = client.get(f"/api/matches/{match_id}").json()
    inn = body["innings"][innings - 1]
    assert inn["overs"] == expected_overs
    assert inn["legal_balls"] == legal_balls        # legal-ball count unchanged


def test_overs_through_a_7_ball_over(store):
    """335994's chase, over 10 (0-based) has seven legal balls, labelled 10.1 .. 10.7 as in Cricsheet."""
    chase = store.matches["335994"].innings[1].deliveries
    over = [d for d in chase if d.over in (9, 10, 11)][4:]
    assert [(f"{d.over}.{d.ball_in_over}", d.is_legal, overs(d)) for d in over] == [
        ("9.5", True, "9.5"), ("9.6", False, "9.5"), ("9.6", True, "10.0"),
        ("10.1", True, "10.1"), ("10.2", True, "10.2"), ("10.3", False, "10.2"), ("10.3", True, "10.3"),
        ("10.4", True, "10.4"), ("10.5", True, "10.5"), ("10.6", True, "11.0"), ("10.7", True, "11.0"),
        ("11.1", True, "11.1"), ("11.2", True, "11.2"), ("11.3", True, "11.3"), ("11.4", True, "11.4"),
        ("11.5", True, "11.5"), ("11.6", True, "12.0"),
    ]


def test_overs_through_a_5_ball_over(store):
    chase = store.matches["336015"].innings[1].deliveries
    over = [d for d in chase if d.over == 14]
    assert [(f"{d.over}.{d.ball_in_over}", overs(d)) for d in over] == [
        ("14.1", "14.1"), ("14.2", "14.2"), ("14.3", "14.2"), ("14.3", "14.3"), ("14.4", "14.4"),
        ("14.5", "14.4"), ("14.5", "14.5"),
    ]
    first_of_next = next(d for d in chase if d.over == 15)
    assert overs(first_of_next) == "15.1"


def test_labels_and_legal_balls_stay_as_recorded(store):
    """Cricsheet compatibility: over.ball_in_over is Cricsheet's actual_delivery; legal-ball numbering unchanged."""
    for m in store.matches.values():
        for inn in m.innings:
            legal = 0
            for d in inn.deliveries:
                if d.actual_delivery is not None:
                    assert f"{d.over}.{d.ball_in_over}" == d.actual_delivery
                if d.is_legal:
                    legal += 1
                    assert d.legal_ball_number == legal
            assert inn.legal_balls == legal


def test_regular_overs_equal_legal_balls_notation(store):
    """Where every over has six legal balls, the result is the usual legal_balls // 6 . legal_balls % 6."""
    irregular = {"335994", "336015", "419155"}
    for match_id in REPLAYABLE - irregular:
        for inn in store.matches[match_id].innings:
            for i in range(1, len(inn.deliveries) + 1):
                part = replace(inn, deliveries=inn.deliveries[:i])
                assert innings_overs(part) == f"{part.legal_balls // 6}.{part.legal_balls % 6}"


# ---- every response agrees: overview, replay timeline, replay steps, Simulated Live ----

@pytest.mark.parametrize("match_id", sorted(REPLAYABLE))
def test_overview_agrees_with_the_replay_timeline(client, match_id):
    detail = client.get(f"/api/matches/{match_id}").json()
    timeline = client.get(f"/api/matches/{match_id}/replay").json()["timeline"]
    for inn in detail["innings"]:
        last = [e for e in timeline if e["kind"] == "delivery" and e["innings"] == inn["number"]][-1]
        legal_in_over = last["ball_in_over"] - (last["legal_ball_number"] is None)
        expected = f"{last['over'] + 1}.0" if legal_in_over >= 6 else f"{last['over']}.{legal_in_over}"
        assert inn["overs"] == expected


def test_replay_steps_and_history_through_the_7_ball_over(store, bundle):
    steps = chase_steps(store.matches["335994"], bundle)
    by_label = {f"{s.delivery.over}.{s.delivery.ball_in_over}": s for s in steps if s.delivery and s.delivery.is_legal}
    assert ReplayStep.of(steps[0]).overs == HistoryPoint.of(steps[0]).overs == "0.0"
    for label, expected in [("10.5", "10.5"), ("10.6", "11.0"), ("10.7", "11.0"), ("11.1", "11.1"), ("11.6", "12.0")]:
        step = by_label[label]
        assert ReplayStep.of(step).overs == HistoryPoint.of(step).overs == expected
    after_7th = ReplayStep.of(by_label["10.7"])
    # legal-ball semantics and model features are unchanged: 67 legal balls bowled, 53 left
    assert (after_7th.legal_balls_bowled, after_7th.balls_remaining) == (67, 53)
    assert ReplayStep.of(steps[-1]).overs == "12.0"


def test_simulated_live_scoreboards_use_the_same_overs(store, bundle):
    """frame() is the Simulated Live core; 2026 has no irregular overs, so 419155 and 335994 stand in."""
    m = store.matches["419155"]               # 7-ball over in the first innings
    n1 = len(m.innings[0].deliveries)
    assert frame(m, n1, bundle, history=False).scoreboard.overs == "20.0"
    assert frame(m, n1 + 1, bundle, history=False).first_innings.overs == "20.0"   # innings break
    assert frame(m, n1 + 2, bundle, history=False).scoreboard.overs == "0.0"       # chase start
    m = store.matches["335994"]               # 7-ball over in the chase
    end = frame(m, final_position(m), bundle, history=False)
    assert (end.scoreboard.overs, end.scoreboard.legal_balls) == ("12.0", 73)
