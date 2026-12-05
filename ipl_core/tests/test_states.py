"""Match states (ipl_core.states): state generation, features, terminal states, labels, no leakage."""

import dataclasses
import json

import pytest

from builders import FIXTURES, ball, chase_match, truncated
from ipl_core.chase import CHASE_LOST, CHASE_WON
from ipl_core.features import FEATURE_COLUMNS
from ipl_core.parse import parse_match
from ipl_core.states import MatchState, match_states

W = lambda n, kind="bowled": ball(0, wickets=[(kind, f"Bat {n}")])  # noqa: E731


def states(data):
    return match_states(parse_match(data, match_id="x"))


def dots(n):
    return [ball(0) for _ in range(n)]


def full_overs(n):
    return [dots(6) for _ in range(n)]


# --- state 0 and per-delivery states -----------------------------------------------------------------

def test_initial_state_before_the_first_chase_ball():
    s0 = states(chase_match(full_overs(20), target=180))[0]
    assert (s0.state_index, s0.delivery_seq, s0.target, s0.runs) == (0, None, 180, 0)
    assert (s0.runs_remaining, s0.balls_remaining, s0.wickets_remaining) == (180, 120, 10)
    assert s0.current_run_rate == 0.0 and s0.required_run_rate == 9.0
    assert (s0.batting_team, s0.bowling_team, s0.venue, s0.season) == ("Team B", "Team A", "Ground X", 2024)
    assert not s0.is_terminal and s0.outcome is None and s0.label == 0
    assert s0.features() == {"runs_remaining": 180, "balls_remaining": 120, "wickets_remaining": 10,
                             "current_run_rate": 0.0, "required_run_rate": 9.0, "batting_team": "Team B",
                             "bowling_team": "Team A", "venue": "Ground X", "season": 2024}
    assert tuple(s0.features()) == FEATURE_COLUMNS and "target" not in s0.features()


def test_one_state_per_chase_delivery_including_wides_and_no_balls():
    over = [ball(0, {"wides": 1}), ball(1), ball(0, {"noballs": 1}), ball(4), *dots(4)]
    result = states(chase_match([over] + full_overs(19), target=150))
    deliveries = 6 + 2 + 19 * 6
    assert len(result) == deliveries + 1
    assert [s.state_index for s in result] == list(range(deliveries + 1))
    assert all(s.delivery_seq == s.state_index for s in result[1:])


def test_wide_before_the_first_legal_ball_changes_runs_but_not_balls_or_run_rate():
    s0, wide = states(chase_match([[ball(0, {"wides": 5})] + dots(6)] + full_overs(19), target=100))[:2]
    assert (wide.runs, wide.runs_remaining) == (5, 95)
    assert wide.balls_remaining == s0.balls_remaining == 120 and wide.legal_balls_bowled == 0
    assert wide.current_run_rate == 0.0                     # no legal ball bowled yet
    assert wide.required_run_rate == 95 * 6 / 120


def test_run_out_off_a_no_ball_takes_a_wicket_without_using_a_ball():
    run_out_nb = ball(1, {"noballs": 1}, wickets=[("run out", "Bat 1")])
    s = states(chase_match([dots(3) + [run_out_nb] + dots(3)] + full_overs(19)))
    before, after = s[3], s[4]
    assert (after.runs - before.runs, after.balls_remaining, after.wickets_remaining) == (2, 117, 9)
    assert before.balls_remaining == 117 and before.wickets_remaining == 10


@pytest.mark.parametrize("extras, legal", [
    ({"byes": 4}, True), ({"legbyes": 2}, True), ({"penalty": 5}, True),
    ({"noballs": 1, "byes": 4}, False), ({"penalty": 5, "wides": 2}, False),
])
def test_extras_add_runs_and_only_wides_and_no_balls_are_illegal(extras, legal):
    s = states(chase_match([[ball(0, extras)] + dots(6)] + full_overs(19)))
    assert s[1].runs == sum(extras.values())
    assert s[1].legal_balls_bowled == int(legal) and s[1].balls_remaining == 120 - int(legal)


@pytest.mark.parametrize("kind, counts", [("retired hurt", False), ("retired not out", False),
                                          ("retired out", True), ("run out", True)])
def test_retirements_and_wickets(kind, counts):
    s = states(chase_match([[W(1, kind)] + dots(5)] + full_overs(19)))
    assert s[1].wickets_fallen == int(counts) and s[1].wickets_remaining == 10 - int(counts)


def test_balls_remaining_follows_recorded_legal_balls_in_a_seven_ball_over():
    s = states(chase_match([dots(7)] + full_overs(19)))
    assert [x.balls_remaining for x in s[6:9]] == [114, 113, 112]        # 7th ball of over 0 counts
    assert s[-1].legal_balls_bowled == 120 and s[-1].is_terminal         # 120 reached one ball early


# --- terminal states and labels ----------------------------------------------------------------------

def test_target_reached_is_terminal_chase_won_and_states_stop_there():
    data = chase_match([[ball(4), ball(6), ball(6), ball(1)]], target=15, winner="Team B")
    s = states(data)
    assert len(s) == 4                                        # state 0 + 3 deliveries; the 4th never used
    assert [x.is_terminal for x in s] == [False, False, False, True]
    last = s[-1]
    assert (last.outcome, last.runs_remaining, last.required_run_rate) == (CHASE_WON, -1, None)
    assert {x.label for x in s} == {1}
    assert all(x.outcome is None and x.required_run_rate is not None for x in s[:-1])


def test_all_out_is_terminal_chase_lost():
    s = states(chase_match([[W(1), W(2), W(3), W(4), W(5), W(6)], [W(7), W(8), W(9), W(10)]]))
    assert len(s) == 11 and s[-1].is_terminal and s[-1].outcome == CHASE_LOST
    assert (s[-1].wickets_remaining, s[-1].balls_remaining, s[-1].required_run_rate) == (0, 110, None)
    assert {x.label for x in s} == {0}
    assert s[-2].wickets_remaining == 1 and not s[-2].is_terminal


def test_120_legal_balls_is_terminal_with_zero_balls_remaining():
    s = states(chase_match(full_overs(20)))
    assert len(s) == 121
    assert (s[-1].balls_remaining, s[-1].outcome, s[-1].required_run_rate) == (0, CHASE_LOST, None)
    assert s[-2].balls_remaining == 1 and s[-2].required_run_rate == 200 * 6


def test_absent_hurt_batter_ends_the_chase_at_nine_wickets_without_changing_earlier_states():
    overs = [[W(1), W(2), W(3), W(4), W(5), W(6)], [W(7), W(8), ball(1), W(9), ball(1)]]
    s = states(chase_match(overs, absent_hurt=["Bat 11"]))
    assert len(s) == 11 and s[-1].is_terminal and s[-1].outcome == CHASE_LOST
    assert (s[-1].wickets_fallen, s[-1].declared_unavailable, s[-1].effective_wickets_lost) == (9, 1, 10)
    assert s[-1].wickets_remaining == 0
    assert all(x.declared_unavailable == 0 and x.wickets_remaining == 10 - x.wickets_fallen for x in s[:-1])


def test_features_are_refused_for_terminal_states():
    s = states(chase_match([[ball(6)]], target=5, winner="Team B"))
    with pytest.raises(ValueError, match="terminal states are never passed to the model"):
        s[-1].features()


def test_undecided_chase_gets_no_label():
    s = states(chase_match([dots(5)] + full_overs(19)))     # 119 legal balls, no terminal state
    assert not any(x.is_terminal for x in s)
    assert {x.label for x in s} == {None}


def test_excluded_match_has_no_states(fixture_match):
    with pytest.raises(ValueError, match="excluded .reduced_overs."):
        match_states(fixture_match("1426298"))


def test_contradictory_winner_is_refused_even_if_not_flagged_by_parsing():
    m = parse_match(chase_match([[ball(6)]], target=5, winner="Team B"), match_id="x")
    with pytest.raises(ValueError, match="contradicts the recorded winner"):
        match_states(dataclasses.replace(m, winner="Team A"))


# --- no future information in earlier states ---------------------------------------------------------

@pytest.mark.parametrize("match_id", ["1082591", "1175358", "335994", "1473453"])
def test_every_state_depends_only_on_deliveries_up_to_it(match_id):
    """Features of state j are identical when the chase is cut off after delivery j (prefix check)."""
    data = json.loads((FIXTURES / f"{match_id}.json").read_text())
    data["innings"][1].pop("absent_hurt", None)     # its inferred point only ever ends the chase
    full = states(data)
    for s in full[:-1]:
        cut = match_states(parse_match(truncated(data, s.state_index), match_id="x"))[-1]
        assert cut.features() == s.features() and cut.state_index == s.state_index


def test_first_innings_and_later_chase_deliveries_never_change_earlier_features():
    a = states(chase_match([[ball(1), ball(1), ball(1)]] + full_overs(19), target=150))
    b = states(chase_match([[ball(1), ball(1), ball(6, wickets=[("caught", "Bat 1")])]] + full_overs(19),
                           target=150))
    assert [x.features() for x in a[:3]] == [x.features() for x in b[:3]]
    assert a[3].features() != b[3].features()


# --- real fixtures -----------------------------------------------------------------------------------

def test_real_chase_values_1082591(fixture_match):
    m = fixture_match("1082591")
    s = match_states(m)
    assert len(s) == len(m.innings[1].deliveries) + 1 and s[-1].is_terminal
    s0, after_first_over = s[0], s[6]
    assert (s0.target, s0.runs_remaining, s0.required_run_rate) == (208, 208, 10.4)
    assert (after_first_over.runs, after_first_over.balls_remaining, after_first_over.current_run_rate) == (11, 114, 11.0)
    assert (s0.batting_team, s0.bowling_team) == ("Royal Challengers Bengaluru", "Sunrisers Hyderabad")
    assert (s0.season, s0.label, s[-1].outcome) == (2017, 0, CHASE_LOST)


@pytest.mark.parametrize("match_id, seq, d_runs, d_legal, d_wickets", [
    ("1304080", 52, 5, 0, 0),    # no-ball + 4 byes
    ("335988", 74, 5, 1, 0),     # 5 penalty runs on a legal delivery
    ("729309", 26, 7, 0, 0),     # wide + 5 penalty runs
    ("1473453", 117, 1, 1, 1),   # non-striker retired out on a scoring ball
])
def test_real_extras_and_wickets_change_states_as_recorded(fixture_match, match_id, seq, d_runs, d_legal, d_wickets):
    m = fixture_match(match_id)
    s = match_states(m)
    before, after = s[seq - 1], s[seq]
    assert after.delivery_seq == seq == m.innings[1].deliveries[seq - 1].seq
    assert after.runs - before.runs == d_runs
    assert after.legal_balls_bowled - before.legal_balls_bowled == d_legal
    assert after.wickets_fallen - before.wickets_fallen == d_wickets


@pytest.mark.parametrize("match_id", ["1082591", "1175358", "1304080", "1359480", "1473453", "335988", "335994",
                                      "336015", "419155", "729309", "734039"])
def test_real_usable_chases_have_consistent_states_and_labels(fixture_match, match_id):
    m = fixture_match(match_id)
    s = match_states(m)
    assert all(isinstance(x, MatchState) for x in s)
    assert [x.is_terminal for x in s] == [False] * (len(s) - 1) + [True]
    assert {x.label for x in s} == {int(m.winner == m.chasing_team)}
    assert (s[-1].outcome == CHASE_WON) == (m.winner == m.chasing_team)
    for x in s[:-1]:
        assert x.runs_remaining >= 1 and 1 <= x.balls_remaining <= 120 and 1 <= x.wickets_remaining <= 10
        assert x.runs_remaining == x.target - x.runs and x.declared_unavailable == 0
