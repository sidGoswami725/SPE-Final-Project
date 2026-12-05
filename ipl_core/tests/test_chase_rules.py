"""Tests for the PROVISIONAL chase rules (ipl_core/chase.py): absent hurt without leakage, 120 legal balls."""

import copy
import json

import pytest

from builders import FIXTURES, ball, chase_match, truncated
from ipl_core.chase import CHASE_LOST, CHASE_WON, chase_progress
from ipl_core.parse import parse_match

W = lambda n: ball(0, wickets=[("bowled", f"Bat {n}")])  # noqa: E731  one dismissal


def progress(data):
    return chase_progress(parse_match(data, match_id="x"))


def without_absent_hurt(data):
    data = copy.deepcopy(data)
    data["innings"][1].pop("absent_hurt", None)
    return data


# nine wickets in 14 deliveries, never reaching a target of 200
NINE_DOWN = [[ball(1), W(1), ball(1), W(2), ball(1), W(3)],
             [W(4), ball(1), W(5), W(6), ball(1), W(7)],
             [W(8), W(9)]]


def test_point_zero():
    [p0, *_] = progress(chase_match(NINE_DOWN)).points
    assert (p0.index, p0.runs_remaining, p0.balls_remaining, p0.wickets_remaining) == (0, 200, 120, 10)
    assert p0.outcome is None


# --- absent hurt: no temporal leakage ----------------------------------------------------------------

def test_absent_hurt_changes_only_the_point_where_the_innings_needs_the_missing_batter():
    with_absent = progress(chase_match(NINE_DOWN, absent_hurt=["Bat 11"])).points
    without = progress(chase_match(NINE_DOWN)).points
    assert len(with_absent) == len(without) == 15
    assert with_absent[:-1] == without[:-1]                      # every earlier point identical
    last = with_absent[-1]
    assert (last.wickets_fallen, last.declared_unavailable, last.effective_wickets_lost) == (9, 1, 10)
    assert last.wickets_remaining == 0 and last.outcome == CHASE_LOST
    assert without[-1].wickets_remaining == 1 and without[-1].outcome is None


def test_two_absent_batters_end_the_innings_at_eight_wickets():
    eight_down = [NINE_DOWN[0], NINE_DOWN[1], [W(8)]]
    with_absent = progress(chase_match(eight_down, absent_hurt=["Bat 10", "Bat 11"])).points
    without = progress(chase_match(eight_down)).points
    assert with_absent[:-1] == without[:-1]
    assert with_absent[-1].wickets_fallen == 8 and with_absent[-1].declared_unavailable == 2
    assert with_absent[-1].outcome == CHASE_LOST


def test_absent_batter_never_needed_changes_nothing():
    won_two_down = [[ball(6), W(1), ball(6), W(2), ball(6), ball(6)]]
    with_absent = progress(chase_match(won_two_down, target=20, absent_hurt=["Bat 11"], winner="Team B"))
    without = progress(chase_match(won_two_down, target=20, winner="Team B"))
    assert with_absent.points == without.points
    assert all(p.declared_unavailable == 0 for p in with_absent.points)
    assert with_absent.points[-1].outcome == CHASE_WON


def test_no_point_depends_on_later_deliveries_or_on_absent_hurt_before_it_is_needed():
    """Prefix check: point j equals what is known after j deliveries, with no absent-hurt entry."""
    data = chase_match(NINE_DOWN, absent_hurt=["Bat 11"])
    full = progress(data).points
    declared_at = next(p.index for p in full if p.declared_unavailable)
    for p in full[:-1]:
        assert p.index < declared_at
        assert progress(without_absent_hurt(truncated(data, p.index))).points[-1] == p


def test_real_absent_hurt_chase_has_no_leakage():
    data = json.loads((FIXTURES / "1175358.json").read_text())
    full = progress(data)
    assert full.deliveries_after_decided == 0 and full.warnings == ()
    last = full.points[-1]
    assert (last.wickets_fallen, last.wickets_remaining, last.outcome) == (9, 0, CHASE_LOST)
    assert [p.index for p in full.points if p.declared_unavailable] == [last.index]
    for p in full.points[:-1]:
        assert progress(without_absent_hurt(truncated(data, p.index))).points[-1] == p


def test_absent_hurt_contradicted_by_later_deliveries_is_reported():
    continues = [NINE_DOWN[0], NINE_DOWN[1], [W(8), W(9), ball(1), ball(1)]]
    result = progress(chase_match(continues, absent_hurt=["Bat 11"]))
    assert result.points[-1].outcome == CHASE_LOST and result.deliveries_after_decided == 2
    assert "2 chase deliveries recorded after the chase was decided" in result.warnings[0]


# --- 120 legal balls -----------------------------------------------------------------------------------

def dot_overs(n, balls=6):
    return [[ball(0) for _ in range(balls)] for _ in range(n)]


def test_chase_is_terminal_at_120_legal_balls():
    points = progress(chase_match(dot_overs(20))).points
    assert len(points) == 121
    assert points[-1].legal_balls_bowled == 120 and points[-1].balls_remaining == 0
    assert points[-1].outcome == CHASE_LOST
    assert all(p.outcome is None and p.balls_remaining >= 1 for p in points[:-1])


def test_illegal_delivery_after_119_legal_balls_is_not_terminal():
    overs = dot_overs(19) + [[ball(0)] * 5 + [ball(0, {"wides": 1}), ball(0)]]
    points = progress(chase_match(overs)).points
    wide_point = points[-2]
    assert (wide_point.legal_balls_bowled, wide_point.balls_remaining, wide_point.outcome) == (119, 1, None)
    assert points[-1].outcome == CHASE_LOST


def test_target_reached_on_the_120th_ball_is_a_win():
    overs = dot_overs(19) + [[ball(0)] * 5 + [ball(6)]]
    last = progress(chase_match(overs, target=6, winner="Team B")).points[-1]
    assert (last.legal_balls_bowled, last.outcome) == (120, CHASE_WON)


def test_seven_ball_over_reaches_120_legal_balls_early_and_count_is_not_clamped():
    overs = dot_overs(1, balls=7) + dot_overs(19)               # 121 legal balls recorded
    data = chase_match(overs)
    m = parse_match(data, match_id="x")
    assert m.innings[1].legal_balls == 121                      # recorded count kept
    result = chase_progress(m)
    assert result.points[-1].legal_balls_bowled == 120 and result.points[-1].outcome == CHASE_LOST
    assert result.deliveries_after_decided == 1
    assert max(p.legal_balls_bowled for p in result.points) == 120


def test_five_ball_over_leaves_a_full_chase_undecided_and_reported():
    # Not in the current snapshot: documented as an unresolved edge case, no rule invented.
    overs = dot_overs(1, balls=5) + dot_overs(19)               # 20 overs but only 119 legal balls
    result = progress(chase_match(overs))
    assert result.points[-1].legal_balls_bowled == 119 and result.points[-1].outcome is None
    assert result.warnings == ("chase ends without a terminal point",)


@pytest.mark.parametrize("match_id", ["335994", "336015", "419155", "1082591", "1304080", "1473453"])
def test_real_chases_end_on_their_last_delivery_with_the_recorded_result(fixture_match, match_id):
    m = fixture_match(match_id)
    result = chase_progress(m)
    assert result.deliveries_after_decided == 0 and result.warnings == ()
    assert result.points[-1].index == len(m.innings[1].deliveries)
    assert (result.points[-1].outcome == CHASE_WON) == (m.winner == m.chasing_team)
    for p in result.points[:-1]:
        assert p.runs_remaining >= 1 and p.balls_remaining >= 1 and p.wickets_remaining >= 1


def test_first_innings_anomaly_does_not_affect_the_chase(fixture_match):
    m = fixture_match("419155")
    assert m.innings[0].legal_balls == 121 and m.target == m.innings[0].runs + 1
    assert chase_progress(m).points[0].balls_remaining == 120


def test_excluded_match_is_rejected(fixture_match):
    with pytest.raises(ValueError, match="excluded"):
        chase_progress(fixture_match("1426298"))


# --- outcome consistency: recorded winner vs the chase rules (A8 safeguard) --------------------------

# 7-ball first over: 121 legal balls recorded; the target of 6 is reached only on the 121st legal ball.
TARGET_AFTER_120 = dot_overs(1, balls=7) + dot_overs(18) + [[ball(0)] * 5 + [ball(6)]]


def test_target_reached_after_120_legal_balls_is_flagged_and_excluded():
    from ipl_core.chase import walk_chase

    m = parse_match(chase_match(TARGET_AFTER_120, target=6, winner="Team B"), match_id="x")
    assert m.excluded_reasons == ("outcome_disagreement",) and m.excluded_reason == "outcome_disagreement"
    assert m.problems == ("outcome disagreement: chase rules give chase_lost after chase delivery 120 "
                          "(0/0, 120 legal balls, target 6) but the recorded winner is Team B",)
    # never turned into training/evaluation states, so it cannot receive a contradictory label
    with pytest.raises(ValueError, match="excluded .outcome_disagreement."):
        chase_progress(m)
    # preserved for audit: every recorded delivery kept, counts not clamped, rules still inspectable
    assert m.innings[1].legal_balls == 121 and m.innings[1].runs == 6 and m.winner == "Team B"
    audit = walk_chase(m.innings[1], m.target)
    assert (audit.points[-1].legal_balls_bowled, audit.points[-1].outcome) == (120, CHASE_LOST)
    assert audit.deliveries_after_decided == 1


def test_recorded_loss_when_the_rules_give_a_win_is_flagged():
    won_early = [[ball(6), ball(6)]]
    m = parse_match(chase_match(won_early, target=10, winner="Team A"), match_id="x")
    assert m.excluded_reasons == ("outcome_disagreement",)
    assert "chase rules give chase_won" in m.problems[0] and "recorded winner is Team A" in m.problems[0]


def test_seven_ball_over_chase_that_agrees_with_the_recorded_winner_stays_usable():
    won_before_120 = dot_overs(1, balls=7) + [[ball(6)]]
    m = parse_match(chase_match(won_before_120, target=6, winner="Team B"), match_id="x")
    assert m.excluded_reasons == () and m.problems == ()
    assert chase_progress(m).points[-1].outcome == CHASE_WON


def test_other_exclusion_rules_take_precedence_and_skip_the_outcome_check():
    data = chase_match(TARGET_AFTER_120, target=6, winner="Team B")
    data["innings"][1]["target"]["overs"] = 19                 # reduced overs: chase rules do not apply
    m = parse_match(data, match_id="x")
    assert m.excluded_reasons == ("reduced_overs",) and m.problems == ()


def test_undecided_chase_is_not_an_outcome_disagreement():
    # A10: no terminal point means no rule outcome to compare; reported by chase_progress instead.
    m = parse_match(chase_match(dot_overs(1, balls=5) + dot_overs(19)), match_id="x")
    assert m.excluded_reasons == ()
    assert chase_progress(m).warnings == ("chase ends without a terminal point",)
