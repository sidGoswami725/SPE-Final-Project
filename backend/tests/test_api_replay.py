"""POST /replay/start, POST /replay/next and GET /replay/state."""

import pytest

from api_support import EXCLUDED, FIXTURES, REPLAYABLE
from ipl_core.labels import delivery_label
from ipl_core.model import BundleCorrupt
from ipl_core.parse import load_match
from ipl_core.states import match_states


def url(match_id, action):
    return f"/api/matches/{match_id}/replay/{action}"


def states(match_id):
    return match_states(load_match(FIXTURES / f"{match_id}.json"))


def walk(client, match_id):
    """Start a replay and advance it to the end; returns every response body, start included."""
    bodies = [client.post(url(match_id, "start")).json()]
    while not bodies[-1]["completed"]:
        r = client.post(url(match_id, "next"))
        assert r.status_code == 200
        bodies.append(r.json())
    return bodies


def test_start_returns_state_zero_with_the_model_probability(client, bundle):
    r = client.post(url("1082591", "start"))
    assert r.status_code == 200
    body = r.json()
    assert body["match_id"] == "1082591" and body["data_source"] == "historical"
    assert body["model_version"] == bundle.version
    assert (body["chasing_team"], body["defending_team"], body["target"]) == (
        "Royal Challengers Bengaluru", "Sunrisers Hyderabad", 208)
    assert (body["position"], body["total_steps"], body["completed"]) == (0, 124, False)
    cur = body["current"]
    assert cur["delivery"] is None and cur["overs"] == "0.0" and (cur["score"], cur["wickets"]) == (0, 0)
    assert (cur["runs_remaining"], cur["balls_remaining"], cur["wickets_remaining"]) == (208, 120, 10)
    assert cur["current_run_rate"] == 0.0 and cur["required_run_rate"] == pytest.approx(10.4)
    assert cur["win_probability"] == bundle.predict_proba(states("1082591")[0])[0]


def test_next_advances_one_delivery(client):
    client.post(url("1082591", "start"))
    body = client.post(url("1082591", "next")).json()
    assert body["position"] == 1
    d = body["current"]["delivery"]
    first = load_match(FIXTURES / "1082591.json").innings[1].deliveries[0]
    assert d == {"seq": 1, "over": 0, "ball_in_over": 1, "legal_ball_number": 1, "is_legal": True,
                 "event": delivery_label(first), "batter": first.batter, "non_striker": first.non_striker,
                 "bowler": first.bowler, "runs_batter": first.runs_batter, "runs_extras": first.runs_extras,
                 "runs_total": first.runs_total, "extras": first.extras, "is_wicket": False,
                 "wicket_kind": None, "player_out": None, "wickets": []}
    assert body["current"]["score"] == first.runs_total and body["current"]["overs"] == "0.1"


@pytest.mark.parametrize("match_id", sorted(REPLAYABLE))
def test_full_replay_follows_ipl_core_states_and_model(client, bundle, match_id):
    expected = states(match_id)
    bodies = walk(client, match_id)
    assert [b["position"] for b in bodies] == list(range(len(expected)))
    assert [b["completed"] for b in bodies] == [False] * (len(expected) - 1) + [True]
    for b, s in zip(bodies, expected):
        cur = b["current"]
        assert (cur["state_index"], cur["score"], cur["wickets"], cur["legal_balls_bowled"]) == (
            s.state_index, s.runs, s.wickets_fallen, s.legal_balls_bowled)
        assert (cur["runs_remaining"], cur["balls_remaining"], cur["wickets_remaining"]) == (
            s.runs_remaining, s.balls_remaining, s.wickets_remaining)
        assert (cur["current_run_rate"], cur["required_run_rate"]) == (s.current_run_rate, s.required_run_rate)
        assert (cur["is_terminal"], cur["outcome"]) == (s.is_terminal, s.outcome)
        assert cur["delivery"] is None if s.state_index == 0 else cur["delivery"]["seq"] == s.delivery_seq
    undecided = [s for s in expected if not s.is_terminal]
    assert [b["current"]["win_probability"] for b in bodies[:-1]] == bundle.predict_proba(undecided)
    assert all(0.0 < b["current"]["win_probability"] < 1.0 for b in bodies[:-1])

    history = client.get(url(match_id, "state")).json()["history"]
    assert [h["win_probability"] for h in history] == [b["current"]["win_probability"] for b in bodies]
    assert [h["state_index"] for h in history] == list(range(len(expected)))


@pytest.mark.parametrize("match_id, outcome, probability", [("335988", "chase_won", 1.0),
                                                            ("1082591", "chase_lost", 0.0)])
def test_deciding_delivery_has_the_exact_outcome_probability(client, match_id, outcome, probability):
    last = walk(client, match_id)[-1]["current"]
    assert last["is_terminal"] and last["outcome"] == outcome
    assert last["win_probability"] == probability and last["required_run_rate"] is None


def test_chase_won_ends_when_target_is_reached(client):
    last = walk(client, "335988")[-1]["current"]
    assert last["score"] >= last["target"] and last["runs_remaining"] <= 0


def test_wides_and_no_balls_do_not_use_up_a_ball(client):
    bodies = walk(client, "1359480")    # 16 wides/no-balls in the chase
    illegal = 0
    for prev, b in zip(bodies, bodies[1:]):
        d = b["current"]["delivery"]
        if not d["is_legal"]:
            illegal += 1
            assert d["legal_ball_number"] is None and ("wd" in d["event"] or "nb" in d["event"])
            assert b["current"]["balls_remaining"] == prev["current"]["balls_remaining"]
            assert b["current"]["score"] == prev["current"]["score"] + d["runs_total"]
        else:
            assert b["current"]["balls_remaining"] == prev["current"]["balls_remaining"] - 1
    assert illegal == 16


def test_absent_hurt_batter_ends_the_chase_one_wicket_early(client):
    last = walk(client, "1175358")[-1]["current"]   # one absent-hurt batter
    assert (last["wickets"], last["wickets_remaining"], last["outcome"]) == (9, 0, "chase_lost")


def test_start_resets_a_replay(client):
    client.post(url("1082591", "start"))
    for _ in range(5):
        client.post(url("1082591", "next"))
    assert client.get(url("1082591", "state")).json()["position"] == 5
    body = client.post(url("1082591", "start")).json()
    assert body["position"] == 0 and body["current"]["delivery"] is None
    state = client.get(url("1082591", "state")).json()
    assert state["position"] == 0 and len(state["history"]) == 1


def test_replays_are_deterministic(client):
    first = walk(client, "1304080")
    second = walk(client, "1304080")
    assert first == second


def test_state_returns_history_in_delivery_order(client):
    client.post(url("1473453", "start"))
    for _ in range(10):
        client.post(url("1473453", "next"))
    state = client.get(url("1473453", "state")).json()
    assert state["position"] == 10 and len(state["history"]) == 11
    assert [h["state_index"] for h in state["history"]] == list(range(11))
    assert state["history"][0]["event"] is None and all(h["event"] for h in state["history"][1:])
    assert state["history"][-1]["win_probability"] == state["current"]["win_probability"]
    assert state["history"][-1]["overs"] == state["current"]["overs"]


def test_replays_of_different_matches_are_independent(client):
    client.post(url("1082591", "start"))
    for _ in range(3):
        client.post(url("1082591", "next"))
    client.post(url("335988", "start"))
    assert client.get(url("1082591", "state")).json()["position"] == 3
    assert client.get(url("335988", "state")).json()["position"] == 0


def test_next_and_state_before_start(client):
    r = client.post(url("1082591", "next"))
    assert r.status_code == 409 and "not started" in r.json()["detail"]
    r = client.get(url("1082591", "state"))
    assert r.status_code == 404 and r.json() == {"detail": "replay not started"}


def test_next_after_the_end_is_409_and_changes_nothing(client):
    last = walk(client, "335994")[-1]
    r = client.post(url("335994", "next"))
    assert r.status_code == 409 and "finished" in r.json()["detail"]
    state = client.get(url("335994", "state")).json()
    assert state["position"] == last["position"] and state["completed"] is True


@pytest.mark.parametrize("action, method", [("start", "post"), ("next", "post"), ("state", "get")])
@pytest.mark.parametrize("match_id", ["999999999", sorted(EXCLUDED)[0]])
def test_unknown_or_excluded_match_is_404(client, action, method, match_id):
    r = getattr(client, method)(url(match_id, action))
    assert r.status_code == 404 and r.json() == {"detail": "match not found"}


@pytest.mark.parametrize("action, method", [("start", "post"), ("next", "post"), ("state", "get")])
def test_malformed_match_id_is_422(client, action, method):
    assert getattr(client, method)(url("not-a-number", action)).status_code == 422


@pytest.mark.parametrize("action, method", [("start", "get"), ("next", "get"), ("state", "post")])
def test_wrong_method_is_405(client, action, method):
    assert getattr(client, method)(url("1082591", action)).status_code == 405


def test_prediction_failure_is_a_clear_500(client):
    class Broken:
        version = "broken"

        def predict_proba(self, rows):
            raise BundleCorrupt("bundle broken produced probabilities outside [0, 1]")

    client.app.state.runtime.bundle = Broken()
    r = client.post(url("1082591", "start"))
    assert r.status_code == 500 and r.json()["detail"].startswith("replay could not be built")
    assert client.get(url("1082591", "state")).status_code == 404   # no half-built replay kept
