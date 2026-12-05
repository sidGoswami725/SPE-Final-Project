"""parse_match on real, unmodified Cricsheet files (data/fixtures/cricsheet/, see its README)."""

import pytest

from builders import FIXTURES, at
from ipl_core.match import FULL_INNINGS_BALLS

ALL_FIXTURES = sorted(p.stem for p in FIXTURES.glob("*.json"))


# --- invariants that hold for every real fixture ----------------------------------------------------

@pytest.mark.parametrize("match_id", ALL_FIXTURES)
def test_derived_ball_numbers_equal_cricsheet_actual_delivery(fixture_match, match_id):
    m = fixture_match(match_id)
    for inn in m.innings + m.super_overs:
        for d in inn.deliveries:
            assert d.actual_delivery == f"{d.over}.{d.ball_in_over}"
    assert not [w for w in m.warnings if "actual_delivery" in w]


@pytest.mark.parametrize("match_id", ALL_FIXTURES)
def test_delivery_runs_extras_and_legality_are_consistent(fixture_match, match_id):
    m = fixture_match(match_id)
    assert m.problems == ()
    for inn in m.innings + m.super_overs:
        legal_numbers = [d.legal_ball_number for d in inn.deliveries if d.is_legal]
        assert legal_numbers == list(range(1, len(legal_numbers) + 1))
        assert [d.seq for d in inn.deliveries] == list(range(1, len(inn.deliveries) + 1))
        for d in inn.deliveries:
            assert d.runs_total == d.runs_batter + d.runs_extras == d.runs_batter + sum(d.extras.values())
            assert d.is_legal == (not d.is_wide and not d.is_no_ball)
            assert (d.legal_ball_number is None) == (not d.is_legal)
            assert d.innings == inn.number
            assert (d.batting_team, d.bowling_team) == (inn.batting_team, inn.bowling_team)


@pytest.mark.parametrize("match_id", ALL_FIXTURES)
def test_match_deliveries_are_both_regular_innings_without_super_overs(fixture_match, match_id):
    m = fixture_match(match_id)
    assert m.deliveries == tuple(d for inn in m.innings for d in inn.deliveries)
    assert {d.innings for d in m.deliveries} <= {1, 2}


# --- a normal match ----------------------------------------------------------------------------------

def test_normal_match_metadata(fixture_match):
    m = fixture_match("1082591")
    assert (m.match_id, m.season, m.season_label, str(m.date)) == ("1082591", 2017, "2017", "2017-04-05")
    assert m.data_version == "1.3.0"
    assert m.excluded_reasons == () and m.excluded_reason is None
    assert m.teams == ("Sunrisers Hyderabad", "Royal Challengers Bengaluru")
    assert m.teams_raw == ("Sunrisers Hyderabad", "Royal Challengers Bangalore")
    assert (m.result_type, m.winner, m.win_by) == ("win", "Sunrisers Hyderabad", {"runs": 35})
    assert (m.defending_team, m.chasing_team) == ("Sunrisers Hyderabad", "Royal Challengers Bengaluru")
    assert m.target == 208 == m.innings[0].runs + 1
    assert (m.innings[0].runs, m.innings[0].wickets_fallen, m.innings[0].legal_balls) == (207, 4, 120)
    assert (m.innings[1].runs, m.innings[1].wickets_fallen, m.innings[1].legal_balls) == (172, 10, 118)
    assert m.innings[1].batting_team_raw == "Royal Challengers Bangalore"


def test_wide_shares_the_number_of_the_next_legal_ball(fixture_match):
    over0 = [d for d in fixture_match("1082591").innings[0].deliveries if d.over == 0]
    assert [d.ball_in_over for d in over0] == [1, 2, 3, 4, 5, 5, 6]
    assert [d.legal_ball_number for d in over0] == [1, 2, 3, 4, None, 5, 6]
    wide = over0[4]
    assert wide.extras == {"wides": 2} and wide.runs_total == 2 and not wide.is_legal
    assert over0[6].extras == {"legbyes": 1} and over0[6].is_legal  # leg-byes are legal


# --- multiple extras on one delivery (decision 2) ---------------------------------------------------

@pytest.mark.parametrize("match_id, ball, extras", [
    ("1304080", "8.3", {"byes": 4, "noballs": 1}),
    ("1359480", "19.1", {"legbyes": 1, "noballs": 1}),
    ("729309", "4.2", {"penalty": 5, "wides": 2}),
])
def test_all_extras_categories_are_preserved_and_no_ball_or_wide_stays_illegal(
        fixture_match, match_id, ball, extras):
    same_number = at(fixture_match(match_id), 2, ball)
    [d] = [x for x in same_number if len(x.extras) > 1]
    assert d.extras == extras
    assert d.runs_extras == sum(extras.values()) and d.runs_total == d.runs_batter + d.runs_extras
    assert not d.is_legal and d.legal_ball_number is None
    # the ball is re-bowled: exactly one delivery with this number is legal, and it comes last
    assert [x.is_legal for x in same_number][-1] and sum(x.is_legal for x in same_number) == 1


def test_penalty_only_delivery_is_a_legal_ball(fixture_match):
    m = fixture_match("335988")
    [d] = at(m, 2, "11.4")
    assert d.extras == {"penalty": 5} and d.runs_total == 5 and d.is_legal
    over = [x for x in m.innings[1].deliveries if x.over == 11]
    assert sum(x.is_legal for x in over) == 6


# --- wickets -----------------------------------------------------------------------------------------

def test_retired_hurt_is_recorded_but_not_a_wicket(fixture_match):
    m = fixture_match("1473469")
    [no_ball, d] = at(m, 2, "5.3")
    assert no_ball.extras == {"noballs": 1}
    assert [(w.kind, w.player_out) for w in d.wickets] == [("retired hurt", "SV Samson")]
    assert not d.is_wicket and d.dismissals == 0 and d.wicket_kind is None and d.player_out is None
    assert (m.innings[1].runs, m.innings[1].wickets_fallen) == (188, 4)


def test_retired_out_counts_as_a_wicket(fixture_match):
    [d] = [x for x in at(fixture_match("1473453"), 2, "18.5") if x.wickets]
    assert d.is_wicket and d.wicket_kind == "retired out" and d.player_out == d.wickets[0].player_out


def test_absent_hurt_keeps_actual_wickets_fallen(fixture_match):
    m = fixture_match("1175358")
    chase = m.innings[1]
    assert chase.absent_hurt == ("JJ Bumrah",)
    assert chase.wickets_fallen == 9          # recorded dismissals, not forced to 10
    assert chase.all_out_at == 9              # innings is over at 9 dismissals
    assert chase.runs < m.target and chase.legal_balls < FULL_INNINGS_BALLS
    assert m.excluded_reasons == () and m.winner == "Delhi Capitals"
    assert "innings 2: absent hurt JJ Bumrah" in m.warnings


# --- miscounted overs (kept, reported) ---------------------------------------------------------------

@pytest.mark.parametrize("match_id, innings, over, balls", [
    ("335994", 2, 10, 7),
    ("336015", 2, 14, 5),
    ("419155", 1, 18, 7),
])
def test_miscounted_overs_are_kept_and_reported(fixture_match, match_id, innings, over, balls):
    m = fixture_match(match_id)
    inn = m.innings[innings - 1]
    legal = [d for d in inn.deliveries if d.over == over and d.is_legal]
    assert len(legal) == balls == inn.miscounted_overs[over]
    assert [d.ball_in_over for d in legal] == list(range(1, balls + 1))
    assert m.excluded_reasons == ()
    assert any(f"over {over}: {balls} legal balls" in w for w in m.warnings)


def test_first_innings_with_121_legal_balls_is_not_clamped(fixture_match):
    m = fixture_match("419155")
    assert m.innings[0].legal_balls == 121
    assert max(d.legal_ball_number or 0 for d in m.innings[0].deliveries) == 121
    assert "innings 1: 121 legal balls (more than 120)" in m.warnings


# --- exclusions (decision 5) -------------------------------------------------------------------------

@pytest.mark.parametrize("match_id, reasons", [
    ("1216517", ("tie",)),
    ("1473469", ("tie",)),
    ("980943", ("dls_or_revised_target", "reduced_overs")),
    ("1426298", ("reduced_overs",)),
    ("1359519", ("no_result", "incomplete_data")),
    ("1473481", ("no_result",)),
])
def test_exclusion_reasons_all_kept_in_contract_order(fixture_match, match_id, reasons):
    m = fixture_match(match_id)
    assert m.excluded_reasons == reasons
    assert m.excluded_reason == reasons[0]


def test_super_overs_are_separate_innings(fixture_match):
    m = fixture_match("1216517")
    assert len(m.innings) == 2 and m.innings[0].runs == m.innings[1].runs == 176
    assert [i.number for i in m.super_overs] == [3, 4, 5, 6]
    assert all(i.is_super_over for i in m.super_overs) and not any(i.is_super_over for i in m.innings)
    assert (m.result_type, m.winner, m.eliminator) == ("tie", None, "Punjab Kings")


def test_dls_match_uses_cricsheet_revised_target(fixture_match):
    m = fixture_match("980943")
    assert m.method == "D/L" and (m.target, m.target_overs) == (61, 11)
    assert m.target != m.innings[0].runs + 1
    assert m.winner == "Rising Pune Supergiant" and "Rising Pune Supergiants" in m.teams_raw


def test_reduced_overs_without_method(fixture_match):
    m = fixture_match("1426298")
    assert m.method is None and m.scheduled_overs == 20 and m.target_overs == 16


def test_one_innings_no_result(fixture_match):
    m = fixture_match("1359519")
    assert len(m.innings) == 1 and m.target is None and m.chasing_team is None
    assert (m.result_type, m.winner) == ("no_result", None)


# --- name standardisation through the parser (decisions 3 and 4) ----------------------------------

def test_renamed_venue_and_teams_are_standardised_and_raw_names_kept(fixture_match):
    m = fixture_match("734039")
    assert m.venue == "Punjab Cricket Association IS Bindra Stadium, Mohali, Chandigarh"
    assert m.venue_raw == "Punjab Cricket Association Stadium, Mohali, Chandigarh"
    assert m.teams == ("Punjab Kings", "Delhi Capitals")
    assert m.teams_raw == ("Kings XI Punjab", "Delhi Daredevils")
    assert m.winner == "Punjab Kings" and m.toss.winner in m.teams
    assert {d.batting_team for d in m.deliveries} == set(m.teams)


def test_defunct_franchise_is_not_merged(fixture_match):
    m = fixture_match("335988")
    assert m.teams == ("Deccan Chargers", "Delhi Capitals")
