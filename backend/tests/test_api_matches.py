"""GET /api/matches and GET /api/matches/{match_id}."""

import pytest

from api_support import EXCLUDED, FIXTURES, REPLAYABLE
from ipl_core.parse import load_match


def test_lists_exactly_the_replayable_matches_newest_first(client):
    body = client.get("/api/matches").json()
    ids = [m["match_id"] for m in body["matches"]]
    assert body["count"] == len(ids) == len(REPLAYABLE) and set(ids) == REPLAYABLE
    dates = [m["date"] for m in body["matches"]]
    assert dates == sorted(dates, reverse=True)


def test_match_summary_fields(client):
    [m] = [m for m in client.get("/api/matches").json()["matches"] if m["match_id"] == "1082591"]
    assert m == {"match_id": "1082591", "date": "2017-04-05", "season": 2017,
                 "teams": ["Sunrisers Hyderabad", "Royal Challengers Bengaluru"],
                 "venue": "Rajiv Gandhi International Stadium, Uppal", "city": "Hyderabad",
                 "winner": "Sunrisers Hyderabad", "win_by": {"runs": 35}, "target": 208,
                 "chasing_team": "Royal Challengers Bengaluru", "defending_team": "Sunrisers Hyderabad"}


def test_filter_by_season_and_team(client):
    seasons = client.get("/api/matches", params={"season": 2008}).json()
    assert seasons["count"] == 3 and all(m["season"] == 2008 for m in seasons["matches"])
    team = client.get("/api/matches", params={"team": "delhi capitals"}).json()   # case-insensitive
    with_delhi = {i for i in REPLAYABLE if "Delhi Capitals" in load_match(FIXTURES / f"{i}.json").teams}
    assert {m["match_id"] for m in team["matches"]} == with_delhi and team["count"] == len(with_delhi) == 7
    both = client.get("/api/matches", params={"season": 2008, "team": "Delhi Capitals"}).json()
    assert both["count"] == 2
    assert client.get("/api/matches", params={"team": "Nobody XI"}).json() == {"count": 0, "matches": []}


@pytest.mark.parametrize("params", [{"season": 1999}, {"season": "abc"}, {"team": ""}, {"team": "x" * 101}])
def test_invalid_filters_are_rejected(client, params):
    assert client.get("/api/matches", params=params).status_code == 422


def test_match_detail_matches_ipl_core(client):
    r = client.get("/api/matches/1082591")
    assert r.status_code == 200
    d = r.json()
    match = load_match(FIXTURES / "1082591.json")
    assert d["target"] == match.target == 208 and d["result"] == "win" and d["season_label"] == "2017"
    assert d["toss"] == {"winner": "Royal Challengers Bengaluru", "decision": "field"}
    assert d["dates"] == ["2017-04-05"]
    first, second = d["innings"]
    assert first == {"number": 1, "batting_team": "Sunrisers Hyderabad", "bowling_team": "Royal Challengers Bengaluru",
                     "runs": 207, "wickets": 4, "overs": "20.0", "legal_balls": 120,
                     "deliveries": len(match.innings[0].deliveries), "extras": 7, "target": None}
    assert (second["runs"], second["wickets"], second["overs"], second["target"]) == (172, 10, "19.4", 208)
    assert second["batting_team"] == d["chasing_team"] == "Royal Challengers Bengaluru"


def test_unknown_match_is_404(client):
    r = client.get("/api/matches/999999999")
    assert r.status_code == 404 and r.json() == {"detail": "match not found"}


@pytest.mark.parametrize("match_id", sorted(EXCLUDED))
def test_excluded_matches_are_not_listed_and_are_404(client, match_id):
    assert match_id not in {m["match_id"] for m in client.get("/api/matches").json()["matches"]}
    assert client.get(f"/api/matches/{match_id}").status_code == 404
    assert client.app.state.runtime.store.skipped[f"{match_id}.json"] == f"excluded: {EXCLUDED[match_id]}"


@pytest.mark.parametrize("match_id", ["abc", "12a", "1" * 13])
def test_malformed_match_id_is_422(client, match_id):
    assert client.get(f"/api/matches/{match_id}").status_code == 422
