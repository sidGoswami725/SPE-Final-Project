"""POST /api/predict: one state's nine FEATURE_COLUMNS values in, P(chasing team wins) out."""

import json

import pytest

from api_support import FIXTURES, make_client
from app.schemas import PredictRequest
from ipl_core import FEATURE_COLUMNS
from ipl_core.parse import load_match
from ipl_core.states import match_states

STATES = match_states(load_match(FIXTURES / "1082591.json"))


def features(**changes):
    """State 10 of 1082591 (undecided), with changes."""
    return {**STATES[10].features(), **changes}


class SpyBundle:
    """The real bundle, recording every predict_proba call."""

    def __init__(self, real):
        self.real, self.calls = real, []
        self.version, self.metadata = real.version, real.metadata

    def predict_proba(self, rows):
        self.calls.append(rows)
        return self.real.predict_proba(rows)


@pytest.fixture
def spy(client):
    spy = SpyBundle(client.app.state.runtime.bundle)
    client.app.state.runtime.bundle = spy
    return spy


def test_request_fields_are_exactly_feature_columns_in_order():
    assert tuple(PredictRequest.model_fields) == FEATURE_COLUMNS


def test_prediction_matches_the_bundle(client, bundle):
    r = client.post("/api/predict", json=features())
    assert r.status_code == 200
    assert r.json() == {"win_probability": bundle.predict_proba(STATES[10])[0], "model_version": bundle.version,
                        "feature_version": 2, "terminal": False, "outcome": None}


def test_every_undecided_state_of_a_match(client, bundle):
    undecided = [s for s in STATES if not s.is_terminal]
    got = [client.post("/api/predict", json=s.features()).json()["win_probability"] for s in undecided]
    assert got == bundle.predict_proba(undecided)


def test_unseen_team_and_venue_are_accepted(client):
    r = client.post("/api/predict", json=features(batting_team="Some New Franchise", venue="New Ground"))
    assert r.status_code == 200 and 0.0 < r.json()["win_probability"] < 1.0


def test_whole_number_rates_and_rounded_required_run_rate_are_accepted(client):
    s = STATES[0].features()                             # rrr 10.4, crr 0.0
    assert client.post("/api/predict", json={**s, "current_run_rate": 0}).status_code == 200
    s10 = features()
    assert client.post("/api/predict", json={**s10, "required_run_rate": round(s10["required_run_rate"], 2)}
                       ).status_code == 200


@pytest.mark.parametrize("name", FEATURE_COLUMNS)
def test_missing_feature_is_422(client, name):
    body = features()
    del body[name]
    r = client.post("/api/predict", json=body)
    assert r.status_code == 422 and r.json()["detail"][0]["type"] == "missing"
    assert r.json()["detail"][0]["loc"] == ["body", name]


@pytest.mark.parametrize("extra", ["target", "match_id", "wickets_fallen"])
def test_extra_field_is_422(client, extra):
    r = client.post("/api/predict", json=features(**{extra: 1}))
    assert r.status_code == 422 and r.json()["detail"][0]["type"] == "extra_forbidden"


@pytest.mark.parametrize("change, error", [
    ({"runs_remaining": 150.0}, "int_type"),
    ({"runs_remaining": "150"}, "int_type"),
    ({"balls_remaining": True}, "int_type"),
    ({"season": "2017"}, "int_type"),
    ({"current_run_rate": "8.5"}, "float_type"),
    ({"batting_team": 7}, "string_type"),
    ({"venue": ""}, "string_too_short"),
    ({"current_run_rate": -0.5}, "greater_than_equal"),
    ({"required_run_rate": -1.0}, "greater_than_equal"),
    ({"balls_remaining": 121}, "less_than_equal"),
    ({"wickets_remaining": 11}, "less_than_equal"),
    ({"wickets_remaining": -1}, "greater_than_equal"),
    ({"season": 1999}, "greater_than_equal"),
])
def test_invalid_value_is_422(client, change, error):
    r = client.post("/api/predict", json=features(**change))
    assert r.status_code == 422 and r.json()["detail"][0]["type"] == error


def test_non_finite_rate_is_422(client):
    body = json.dumps(features()).replace(json.dumps(features()["current_run_rate"]), "NaN", 1)
    r = client.post("/api/predict", content=body, headers={"content-type": "application/json"})
    assert r.status_code == 422 and r.json()["detail"][0]["type"] == "finite_number"


@pytest.mark.parametrize("body", ["not json", "[]", "null"])
def test_malformed_body_is_422(client, body):
    assert client.post("/api/predict", content=body, headers={"content-type": "application/json"}
                       ).status_code == 422


def test_undecided_state_without_required_run_rate_is_422(client):
    r = client.post("/api/predict", json=features(required_run_rate=None))
    assert r.status_code == 422 and "required_run_rate is required" in r.json()["detail"][0]["msg"]


def test_required_run_rate_that_contradicts_the_other_features_is_422(client):
    r = client.post("/api/predict", json=features(required_run_rate=features()["required_run_rate"] + 1))
    assert r.status_code == 422 and "contradicts" in r.json()["detail"][0]["msg"]


@pytest.mark.parametrize("change, outcome, probability", [
    ({"runs_remaining": 0, "required_run_rate": None}, "chase_won", 1.0),               # target reached
    ({"runs_remaining": -4, "required_run_rate": None}, "chase_won", 1.0),
    ({"runs_remaining": 0, "wickets_remaining": 0, "required_run_rate": None}, "chase_won", 1.0),  # won first
    ({"runs_remaining": 0, "balls_remaining": 0, "required_run_rate": None}, "chase_won", 1.0),
    ({"wickets_remaining": 0, "required_run_rate": None}, "chase_lost", 0.0),            # all out
    ({"balls_remaining": 0, "required_run_rate": None}, "chase_lost", 0.0),              # 120 legal balls
    ({"balls_remaining": -1, "required_run_rate": None}, "chase_lost", 0.0),             # 7-ball over: unclamped
    ({"wickets_remaining": 0, "required_run_rate": 3.0}, "chase_lost", 0.0),            # rrr ignored once decided
])
def test_terminal_state_returns_the_exact_outcome_without_calling_the_model(client, spy, change, outcome,
                                                                            probability):
    r = client.post("/api/predict", json=features(**change))
    assert r.status_code == 200
    assert r.json() == {"win_probability": probability, "model_version": spy.version, "feature_version": 2,
                        "terminal": True, "outcome": outcome}
    assert spy.calls == []


def test_real_terminal_state_matches_ipl_core(client, spy):
    last = STATES[-1]
    assert last.is_terminal and last.outcome == "chase_lost"
    body = {name: getattr(last, name) for name in FEATURE_COLUMNS}   # required_run_rate is None
    assert client.post("/api/predict", json=body).json()["outcome"] == last.outcome
    assert spy.calls == []


def test_undecided_state_calls_the_model_once(client, spy):
    client.post("/api/predict", json=features())
    assert len(spy.calls) == 1


@pytest.mark.parametrize("change", [{"balls_remaining": 0}, {"wickets_remaining": 0}])
def test_level_scores_at_the_end_are_a_tie_and_rejected(client, spy, change):
    r = client.post("/api/predict", json=features(runs_remaining=1, required_run_rate=None, **change))
    assert r.status_code == 422 and "tie" in r.json()["detail"][0]["msg"]
    assert spy.calls == []


def test_model_not_loaded_is_503(tmp_path):
    with make_client(model_dir=tmp_path) as c:
        r = c.post("/api/predict", json=features())
    assert r.status_code == 503 and r.json()["detail"].startswith("model not loaded")
