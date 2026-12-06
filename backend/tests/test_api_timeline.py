"""GET /api/matches/{match_id}/replay: the complete ball-by-ball timeline of both innings."""

import json

import pytest

from api_support import EXCLUDED, FIXTURES, REPLAYABLE, make_client
from ipl_core.labels import delivery_label
from ipl_core.parse import load_match
from ipl_core.states import match_states

DELIVERY_KEYS = ["seq", "kind", "innings", "over", "ball_in_over", "legal_ball_number", "batting_team", "event",
                 "batter", "bowler", "score", "wickets", "state", "win_probability", "outcome", "delivery"]


def timeline(client, match_id):
    r = client.get(f"/api/matches/{match_id}/replay")
    assert r.status_code == 200
    return r.json()


def test_header_carries_the_loaded_model_and_historical_source(client, bundle):
    body = timeline(client, "1082591")
    assert {k: v for k, v in body.items() if k != "timeline"} == {
        "match_id": "1082591", "data_source": "historical", "model_version": bundle.version,
        "chasing_team": "Royal Challengers Bengaluru", "defending_team": "Sunrisers Hyderabad", "target": 208}


@pytest.mark.parametrize("match_id", sorted(REPLAYABLE))
def test_timeline_covers_both_innings_in_cricsheet_order(client, match_id):
    match = load_match(FIXTURES / f"{match_id}.json")
    first, chase = match.innings
    entries = timeline(client, match_id)["timeline"]
    n1, n2 = len(first.deliveries), len(match_states(match)) - 1
    assert len(chase.deliveries) == n2          # every usable chase ends on its last recorded delivery
    assert [e["seq"] for e in entries] == list(range(1, n1 + n2 + 3))
    assert [e["kind"] for e in entries] == ["delivery"] * n1 + ["innings_break", "chase_start"] + ["delivery"] * n2
    deliveries = [e for e in entries if e["kind"] == "delivery"]
    for e, d in zip(deliveries, first.deliveries + chase.deliveries, strict=True):
        assert list(e) == DELIVERY_KEYS
        assert (e["innings"], e["over"], e["ball_in_over"], e["legal_ball_number"]) == (
            d.innings, d.over, d.ball_in_over, d.legal_ball_number)
        assert (e["batting_team"], e["batter"], e["bowler"], e["event"]) == (
            d.batting_team, d.batter, d.bowler, delivery_label(d))
    assert entries[n1] == {"seq": n1 + 1, "kind": "innings_break", "innings": None, "target": match.target,
                           "state": None, "win_probability": None}


@pytest.mark.parametrize("match_id", sorted(REPLAYABLE))
def test_first_innings_has_scores_but_no_state_or_probability(client, match_id):
    first = load_match(FIXTURES / f"{match_id}.json").innings[0]
    entries = [e for e in timeline(client, match_id)["timeline"] if e["innings"] == 1]
    assert len(entries) == len(first.deliveries)
    assert all(e["state"] is None and e["win_probability"] is None and e["outcome"] is None for e in entries)
    scores = [e["score"] for e in entries]
    assert scores == sorted(scores) and scores[-1] == first.runs and entries[-1]["wickets"] == first.wickets_fallen


@pytest.mark.parametrize("match_id", sorted(REPLAYABLE))
def test_chase_entries_carry_the_post_delivery_state_and_probability(client, bundle, match_id):
    states = match_states(load_match(FIXTURES / f"{match_id}.json"))
    entries = [e for e in timeline(client, match_id)["timeline"] if e["kind"] in ("chase_start", "delivery")
               and e["innings"] == 2]
    assert len(entries) == len(states) and entries[0]["kind"] == "chase_start"
    undecided = [s for s in states if not s.is_terminal]
    probabilities = bundle.predict_proba(undecided)
    for e, s, p in zip(entries, undecided, probabilities, strict=False):
        assert e["state"] == {"runs_remaining": s.runs_remaining, "balls_remaining": s.balls_remaining,
                              "wickets_remaining": s.wickets_remaining, "current_run_rate": s.current_run_rate,
                              "required_run_rate": s.required_run_rate}
        assert (e["score"], e["wickets"], e["win_probability"], e["outcome"] if e["kind"] == "delivery" else None
                ) == (s.runs, s.wickets_fallen, p, None)
    last, final = entries[-1], states[-1]
    assert final.is_terminal and last["outcome"] == final.outcome
    assert last["win_probability"] == (1.0 if final.outcome == "chase_won" else 0.0)
    assert (last["score"], last["wickets"]) == (final.runs, final.wickets_fallen)
    assert last["state"] == {"runs_remaining": final.runs_remaining, "balls_remaining": final.balls_remaining,
                             "wickets_remaining": final.wickets_remaining,
                             "current_run_rate": final.current_run_rate, "required_run_rate": None}


@pytest.mark.parametrize("match_id, final", [
    ("335988", {"outcome": "chase_won", "win_probability": 1.0, "score": 143, "wickets": 1,   # won by 9 wkts
                "state": {"runs_remaining": 0, "balls_remaining": 42, "wickets_remaining": 9,
                          "current_run_rate": 11.0, "required_run_rate": None}}),
    ("1082591", {"outcome": "chase_lost", "win_probability": 0.0, "score": 172, "wickets": 10,
                 "state": {"runs_remaining": 36, "balls_remaining": 2, "wickets_remaining": 0,
                           "current_run_rate": 8.745762711864407, "required_run_rate": None}}),
    ("1473453", {"outcome": "chase_lost", "win_probability": 0.0, "score": 191, "wickets": 5,
                 "state": {"runs_remaining": 13, "balls_remaining": 0, "wickets_remaining": 5,
                           "current_run_rate": 9.55, "required_run_rate": None}}),
    ("1175358", {"outcome": "chase_lost", "win_probability": 0.0, "score": 176, "wickets": 9,   # 1 absent hurt
                 "state": {"runs_remaining": 38, "balls_remaining": 4, "wickets_remaining": 0,
                           "current_run_rate": 176 * 6 / 116, "required_run_rate": None}}),
])
def test_deciding_delivery_carries_the_complete_final_state(client, match_id, final):
    last = timeline(client, match_id)["timeline"][-1]
    assert last["kind"] == "delivery" and last["innings"] == 2
    assert {k: last[k] for k in final} == final


def test_terminal_states_never_reach_the_model(client):
    real = client.app.state.runtime.bundle
    seen = []

    class Spy:
        version, metadata = real.version, real.metadata

        def predict_proba(self, rows):
            seen.extend(rows)
            return real.predict_proba(rows)

    client.app.state.runtime.bundle = Spy()
    for match_id in sorted(REPLAYABLE):
        timeline(client, match_id)
        states = match_states(load_match(FIXTURES / f"{match_id}.json"))
        assert sum(s.is_terminal for s in states) == 1
    assert seen and not any(s.is_terminal for s in seen)
    assert len(seen) == sum(len(match_states(load_match(FIXTURES / f"{i}.json"))) - 1 for i in REPLAYABLE)


def test_timeline_and_step_replay_share_the_same_probabilities(client):
    probabilities = [e["win_probability"] for e in timeline(client, "1304080")["timeline"] if e["innings"] == 2]
    client.post("/api/matches/1304080/replay/start")
    while client.post("/api/matches/1304080/replay/next").status_code == 200:
        pass
    history = client.get("/api/matches/1304080/replay/state").json()["history"]
    assert probabilities == [h["win_probability"] for h in history]


def test_wides_and_no_balls_keep_order_and_do_not_advance_the_legal_ball_count(client):
    chase = [e for e in timeline(client, "1359480")["timeline"] if e["kind"] == "delivery" and e["innings"] == 2]
    illegal = [e for e in chase if e["legal_ball_number"] is None]
    assert len(illegal) == 16 and all("wd" in e["event"] or "nb" in e["event"] for e in illegal)
    legal_numbers = [e["legal_ball_number"] for e in chase if e["legal_ball_number"] is not None]
    assert legal_numbers == list(range(1, len(legal_numbers) + 1))
    for prev, e in zip(chase, chase[1:]):
        if e["legal_ball_number"] is None:
            assert e["state"]["balls_remaining"] == prev["state"]["balls_remaining"]
            assert e["score"] == prev["score"] + e["delivery"]["runs_total"]


@pytest.mark.parametrize("match_id, innings, over, ball, event, extras", [
    ("1304080", 2, 8, 3, "nb+4b", {"noballs": 1, "byes": 4}),
    ("1359480", 2, 19, 1, "nb+1lb", {"noballs": 1, "legbyes": 1}),
    ("729309", 2, 4, 2, "2wd+5p", {"wides": 2, "penalty": 5}),
    ("335988", 2, 11, 4, "5p", {"penalty": 5}),
])
def test_structured_extras_are_preserved(client, match_id, innings, over, ball, event, extras):
    [e] = [e for e in timeline(client, match_id)["timeline"] if e["kind"] == "delivery"
           and (e["innings"], e["over"], e["ball_in_over"], e["event"]) == (innings, over, ball, event)]
    assert e["delivery"]["extras"] == extras
    assert e["delivery"]["runs_extras"] == sum(extras.values())
    assert e["delivery"]["runs_total"] == e["delivery"]["runs_batter"] + e["delivery"]["runs_extras"]


def test_retired_hurt_is_kept_as_a_wicket_entry_but_not_counted(client):
    entries = timeline(client, "729309")["timeline"]
    [e] = [e for e in entries if e.get("event") == "1lb+rh"]      # 729309, first innings ball 19.5
    prev = entries[entries.index(e) - 1]
    assert e["delivery"]["wickets"] == [{"kind": "retired hurt", "player_out": "Harbhajan Singh", "fielders": []}]
    assert e["wickets"] == prev["wickets"]


def test_multiple_wicket_entries_on_one_delivery_are_all_kept(tmp_path):
    data = json.loads((FIXTURES / "1082591.json").read_text())
    delivery = data["innings"][0]["overs"][3]["deliveries"][2]
    delivery["wickets"] = [
        {"kind": "run out", "player_out": delivery["non_striker"], "fielders": [{"name": "Fielder One"}]},
        {"kind": "retired hurt", "player_out": delivery["batter"]},
    ]
    (tmp_path / "1082591.json").write_text(json.dumps(data))
    with make_client(replay_data_dir=tmp_path) as c:
        entries = timeline(c, "1082591")["timeline"]
    e = next(e for e in entries if (e["innings"], e["over"], e["ball_in_over"]) == (1, 3, 3)
             and e["batter"] == delivery["batter"])
    assert e["delivery"]["wickets"] == [
        {"kind": "run out", "player_out": delivery["non_striker"], "fielders": ["Fielder One"]},
        {"kind": "retired hurt", "player_out": delivery["batter"], "fielders": []}]
    assert e["event"].startswith("W") and e["event"].endswith("rh")
    assert e["wickets"] == entries[entries.index(e) - 1]["wickets"] + 1     # only the dismissal counts


def test_timeline_is_deterministic(client):
    assert timeline(client, "1473453") == timeline(client, "1473453")


@pytest.mark.parametrize("match_id", ["999999999", *sorted(EXCLUDED)])
def test_unknown_or_excluded_match_is_404(client, match_id):
    r = client.get(f"/api/matches/{match_id}/replay")
    assert r.status_code == 404 and r.json() == {"detail": "match not found"}


def test_malformed_match_id_is_422(client):
    assert client.get("/api/matches/abc/replay").status_code == 422


def test_model_not_loaded_is_503(tmp_path):
    with make_client(model_dir=tmp_path) as c:
        r = c.get("/api/matches/1082591/replay")
    assert r.status_code == 503 and r.json()["detail"].startswith("model not loaded")


def test_model_is_not_reloaded_per_request(monkeypatch):
    import app.main
    calls = []
    real = app.main.load_champion
    monkeypatch.setattr(app.main, "load_champion", lambda d: calls.append(d) or real(d))
    with make_client() as c:
        for match_id in sorted(REPLAYABLE)[:3]:
            timeline(c, match_id)
    assert len(calls) == 1


def test_prediction_failure_is_a_clear_500(client):
    class Broken:
        version = "broken"

        def predict_proba(self, rows):
            raise ValueError("bad row")

    client.app.state.runtime.bundle = Broken()
    r = client.get("/api/matches/1082591/replay")
    assert r.status_code == 500 and r.json()["detail"].startswith("replay could not be built")

