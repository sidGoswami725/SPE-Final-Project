import pytest

from ipl_core.names import TEAM_ALIASES, VENUE_ALIASES, standard_team, standard_venue


@pytest.mark.parametrize("raw, standard", [
    ("Delhi Daredevils", "Delhi Capitals"),
    ("Kings XI Punjab", "Punjab Kings"),
    ("Royal Challengers Bangalore", "Royal Challengers Bengaluru"),
    ("Rising Pune Supergiants", "Rising Pune Supergiant"),
])
def test_renamed_franchises_map_to_current_name(raw, standard):
    assert standard_team(raw) == standard


@pytest.mark.parametrize("team", [
    "Deccan Chargers", "Sunrisers Hyderabad", "Gujarat Lions", "Gujarat Titans", "Pune Warriors",
    "Kochi Tuskers Kerala", "Rising Pune Supergiant", "Royal Challengers Bengaluru", "Unknown XI",
])
def test_distinct_and_current_teams_are_unchanged(team):
    assert standard_team(team) == team


@pytest.mark.parametrize("raw, standard", [
    ("Feroz Shah Kotla, Delhi", "Arun Jaitley Stadium"),
    ("Sardar Patel Stadium, Motera, Ahmedabad", "Narendra Modi Stadium, Ahmedabad"),
    ("Punjab Cricket Association Stadium, Mohali, Chandigarh",
     "Punjab Cricket Association IS Bindra Stadium, Mohali, Chandigarh"),
    ("Subrata Roy Sahara Stadium, Pune", "Maharashtra Cricket Association Stadium, Pune"),
    ("M Chinnaswamy Stadium, Bangalore", "M Chinnaswamy Stadium, Bengaluru"),
])
def test_venue_aliases(raw, standard):
    assert standard_venue(raw) == standard


def test_mullanpur_stays_separate_and_unknown_venues_keep_raw_name():
    mullanpur = "Maharaja Yadavindra Singh International Cricket Stadium, New Chandigarh"
    assert standard_venue(mullanpur) == mullanpur
    assert standard_venue("Some New Ground, Somewhere") == "Some New Ground, Somewhere"


def test_alias_targets_are_standard_names():
    # A standard name must not itself be an alias (no chains, idempotent).
    for table, fn in ((TEAM_ALIASES, standard_team), (VENUE_ALIASES, standard_venue)):
        for target in table.values():
            assert target not in table
            assert fn(fn(target)) == target
