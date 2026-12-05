"""Edge cases that the real fixtures do not exercise, built from minimal synthetic Cricsheet JSON."""

import pytest

from builders import ball, innings, match, simple_match
from ipl_core.parse import CricsheetFormatError, parse_match


def test_simple_synthetic_match_parses_as_usable():
    m = parse_match(simple_match(), match_id="x1")
    assert m.excluded_reasons == () and m.problems == () and m.warnings == ()
    assert (m.target, m.innings[0].runs, m.innings[1].runs) == (7, 6, 3)
    assert m.toss.winner == "Team A" and m.season == 2024


def test_target_defaults_to_first_innings_total_plus_one():
    data = simple_match()
    del data["innings"][1]["target"]
    m = parse_match(data, match_id="x")
    assert m.target == 7 and m.target_overs is None and m.excluded_reasons == ()


def test_scheduled_overs_below_20_is_reduced_overs():
    assert parse_match(simple_match(overs=10), match_id="x").excluded_reasons == ("reduced_overs",)


def test_missing_info_overs_means_a_20_over_match():
    m = parse_match(simple_match(overs=None), match_id="x")
    assert m.scheduled_overs == 20 and m.excluded_reasons == ()


def test_season_is_the_year_of_the_first_date():
    m = parse_match(simple_match(dates=("2020-11-10",), season="2020/21"), match_id="x")
    assert (m.season, m.season_label) == (2020, "2020/21")


def test_unparseable_delivery_makes_incomplete_data_without_raising():
    data = simple_match(outcome={"result": "tie", "eliminator": "Team A"})
    data["innings"][1]["overs"][0]["deliveries"][2]["runs"]["total"] = 9
    m = parse_match(data, match_id="x")
    assert m.excluded_reasons == ("tie", "incomplete_data") and m.excluded_reason == "tie"
    assert len(m.problems) == 1 and "runs.total" in m.problems[0]
    assert len(m.innings[1].deliveries) == 5  # the bad delivery is skipped, others kept


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d.update(extras={"bonus": 1}, runs={"batter": 0, "extras": 1, "total": 1}), "unknown extras kind"),
    (lambda d: d.update(extras={"wides": 2}), "does not add up"),
    (lambda d: d["runs"].update(batter=-1, total=-1), "non-negative"),
    (lambda d: d.pop("bowler"), "bowler"),
    (lambda d: d.update(wickets=[{"kind": "bowled"}]), "player_out"),
])
def test_invalid_delivery_fields_are_problems(mutate, message):
    data = simple_match()
    mutate(data["innings"][1]["overs"][0]["deliveries"][0])
    m = parse_match(data, match_id="x")
    assert m.excluded_reason == "incomplete_data"
    assert message in m.problems[0]


def test_batting_team_not_in_match_teams_is_a_problem():
    data = simple_match()
    data["innings"][1]["team"] = "Team C"
    assert "is not one of the match teams" in parse_match(data, match_id="x").problems[0]


def test_over_numbers_out_of_order_are_a_problem():
    data = simple_match()
    data["innings"][0]["overs"].append({"over": 0, "deliveries": [ball(1)]})
    assert "out of order" in parse_match(data, match_id="x").problems[0]


def test_retired_not_out_and_multiple_wickets_on_one_delivery():
    first = innings("Team A", [[ball(1)] * 5 + [ball(0, wickets=[("retired not out", "Bat 1")])]])
    two_out = ball(0, wickets=[("run out", "Bat 1"), ("run out", "Bat 2")])
    second = innings("Team B", [[two_out] + [ball(0)] * 5], target={"overs": 20, "runs": 6})
    m = parse_match(match([first, second]), match_id="x")
    assert m.innings[0].wickets_fallen == 0
    d = m.innings[1].deliveries[0]
    assert d.dismissals == 2 and d.is_wicket and d.player_out == "Bat 1"
    assert m.innings[1].wickets_fallen == 2


def test_innings_starting_with_illegal_deliveries():
    second = innings("Team B", [[ball(0, {"wides": 1}), ball(0, {"noballs": 1}), ball(4)]],
                     target={"overs": 20, "runs": 7})
    first = innings("Team A", [[ball(1)] * 6])
    ds = parse_match(match([first, second]), match_id="x").innings[1].deliveries
    assert [(d.ball_in_over, d.legal_ball_number) for d in ds] == [(1, None), (1, None), (1, 1)]


def test_missing_actual_delivery_is_allowed_and_mismatch_is_only_a_warning():
    data = simple_match()
    data["innings"][1]["overs"][0]["deliveries"][1]["actual_delivery"] = "0.5"
    m = parse_match(data, match_id="x")
    assert m.innings[0].deliveries[0].actual_delivery is None
    assert m.excluded_reasons == ()
    assert m.warnings == ("innings 2 delivery 2: derived ball 0.2 != actual_delivery 0.5",)


def test_unknown_team_and_venue_keep_raw_names():
    m = parse_match(simple_match(venue="Brand New Ground"), match_id="x")
    assert m.venue == m.venue_raw == "Brand New Ground" and m.teams == m.teams_raw


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d["meta"].update(data_version="2.0.0"), "unsupported Cricsheet data_version"),
    (lambda d: d["info"].pop("dates"), "missing or invalid match metadata"),
    (lambda d: d["info"].update(teams=["A", "B", "C"]), "exactly two teams"),
    (lambda d: d["info"].update(dates=["not a date"]), "missing or invalid match metadata"),
    (lambda d: d.pop("innings"), "missing or invalid match metadata"),
])
def test_invalid_match_metadata_raises(mutate, message):
    data = simple_match()
    mutate(data)
    with pytest.raises(CricsheetFormatError, match=message):
        parse_match(data, match_id="x")


def test_win_without_valid_winner_is_a_problem():
    m = parse_match(simple_match(outcome={"by": {"runs": 1}}), match_id="x")
    assert m.excluded_reason == "incomplete_data" and "winner" in m.problems[0]


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d["innings"].append(innings("Team A", [[ball(1)]])), "3 regular innings"),
    (lambda d: d["info"].update(outcome={"result": "draw"}), "unknown outcome result"),
    (lambda d: d["innings"][1].pop("overs"), "innings 2: no overs"),
    (lambda d: d["innings"][1].update(miscounted_overs={"3": {"umpire": "X"}}), "invalid miscounted_overs"),
])
def test_malformed_innings_and_outcome_are_problems(mutate, message):
    data = simple_match()
    mutate(data)
    m = parse_match(data, match_id="x")
    assert m.excluded_reason == "incomplete_data" or "incomplete_data" in m.excluded_reasons
    assert any(message in p for p in m.problems)


def test_outcome_that_is_not_an_object_raises():
    data = simple_match()
    data["info"]["outcome"] = "won"
    with pytest.raises(CricsheetFormatError):
        parse_match(data, match_id="x")
