"""Structured logs (app.observability, docs/contracts.md section 6): valid JSON, the intended fields only,
request duration, and nothing sensitive (query strings, cursors, session ids, headers, free-text names).

The tests read what the app really writes to stdout (pytest's capsys), so they cover the formatter and
the logging configuration that run in the container.
"""

import json
import logging
import re
import sys
import uuid

import pytest
from fastapi.testclient import TestClient

from api_support import CHAMPION, FIXTURES, MODELS, make_client
from app.config import Settings
from app.main import create_app
from app.observability import LOGGER_NAME, OTHER, JsonFormatter, configure_logging
from ipl_core.parse import load_match
from ipl_core.states import match_states
from test_simulated_live import LIVE, SECRET, redate

COMMON = {"ts", "level", "service", "instance", "git_commit", "logger", "event", "message"}
HTTP_KEYS = COMMON | {"method", "route", "path", "status", "latency_ms", "request_id", "model_version"}
PREDICTION_KEYS = COMMON | {"prediction_type", "match_id", "teams", "venue", "model_version", "win_probability",
                            "latency_ms", "request_id"}
REPLAY_KEYS = COMMON | {"prediction_type", "match_id", "teams", "venue", "model_version", "n_timeline_entries",
                        "latency_ms", "request_id"}
TS = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
BASE = "/api/simulated-live"
STATE = match_states(load_match(FIXTURES / "1082591.json"))[10]   # undecided


def read(capsys):
    """(raw stdout, parsed lines); fails if any line is not a JSON object."""
    raw = capsys.readouterr().out
    lines = [json.loads(line) for line in raw.splitlines() if line.strip()]
    assert all(isinstance(line, dict) for line in lines)
    return raw, lines


def events(lines, name):
    return [line for line in lines if line["event"] == name]


@pytest.fixture
def live_dir(tmp_path):
    for day, mid in enumerate(LIVE, start=1):
        (tmp_path / f"{mid}.json").write_text(json.dumps(redate(mid, day)))
    return tmp_path


# --------------------------------------------------------------------------------------------------
# Format and startup
# --------------------------------------------------------------------------------------------------

def test_every_line_is_json_with_the_common_fields(capsys):
    with make_client(git_commit="0123456789abcdef") as c:
        c.get("/api/matches")
        c.get("/api/matches/1082591/replay")
    _, lines = read(capsys)
    assert len(lines) >= 4
    for line in lines:
        assert COMMON <= line.keys()
        assert TS.match(line["ts"]) and line["level"] in {"INFO", "WARNING", "ERROR"}
        assert line["service"] == "ipl-backend" and line["git_commit"] == "0123456789abcdef"
        assert line["instance"]


def test_model_version_is_logged_at_startup(capsys):
    with make_client():
        pass
    _, lines = read(capsys)
    [loaded] = events(lines, "model_loaded")
    assert loaded["level"] == "INFO" and loaded["model_version"] == CHAMPION and loaded["feature_version"] == 2
    [matches] = events(lines, "matches_loaded")
    assert matches["served"] == 11


def test_startup_error_and_failing_probe_are_logged(capsys, tmp_path):
    with make_client(model_dir=tmp_path) as c:      # no model: /health answers 503
        assert c.get("/health").status_code == 503
    _, lines = read(capsys)
    [error] = events(lines, "startup_error")
    assert error["level"] == "ERROR" and error["component"] == "model"
    [probe] = events(lines, "http_request")
    assert probe["path"] == "/health" and probe["status"] == 503 and probe["model_version"] is None


def test_text_format_for_local_development(capsys):
    with make_client(log_format="text") as c:
        c.get("/api/matches")
    raw = capsys.readouterr().out
    assert f"model_version={CHAMPION}" in raw and "route=/api/matches" in raw
    assert not raw.lstrip().startswith("{")


def test_configure_logging_is_idempotent_and_replaces_the_uvicorn_access_log():
    configure_logging("json")
    configure_logging("json")
    app_logger = logging.getLogger(LOGGER_NAME)
    assert [h.get_name() for h in app_logger.handlers].count("ipl-backend-structured") == 1
    assert app_logger.level == logging.INFO
    assert len(logging.getLogger("uvicorn").handlers) == 1
    assert logging.getLogger("uvicorn.access").disabled   # it would log query strings


def test_non_finite_values_and_exceptions_stay_valid_json():
    try:
        raise ValueError("boom")
    except ValueError:
        record = logging.LogRecord(LOGGER_NAME, logging.ERROR, __file__, 1, "failed", None, sys.exc_info())
    record.event, record.fields = "x", {"value": float("nan"), "ts": "not allowed to override"}
    line = json.loads(JsonFormatter({"service": "s"}).format(record))
    assert line["value"] is None and line["error_type"] == "ValueError" and "boom" in line["stack_trace"]
    assert TS.match(line["ts"]) and line["event"] == "x"


# --------------------------------------------------------------------------------------------------
# http_request
# --------------------------------------------------------------------------------------------------

def test_http_request_event_has_duration_route_and_request_id(capsys):
    with make_client() as c:
        assert c.get("/api/matches/1082591/replay", headers={"X-Request-ID": "nginx-req-42"}).status_code == 200
    _, lines = read(capsys)
    [req] = events(lines, "http_request")
    assert req.keys() == HTTP_KEYS
    assert req["method"] == "GET" and req["status"] == 200 and req["level"] == "INFO"
    assert req["route"] == "/api/matches/{match_id}/replay" and req["path"] == "/api/matches/1082591/replay"
    assert isinstance(req["latency_ms"], float) and req["latency_ms"] > 0
    assert req["request_id"] == "nginx-req-42" and req["model_version"] == CHAMPION


@pytest.mark.parametrize("header", ["has spaces", "x" * 65, "quote\"inside"])
def test_unusable_request_id_header_is_replaced_by_a_uuid(capsys, header):
    with make_client() as c:
        c.get("/api/matches", headers={"X-Request-ID": header})
    raw, lines = read(capsys)
    [req] = events(lines, "http_request")
    assert str(uuid.UUID(req["request_id"])) == req["request_id"] and header not in raw


def test_successful_probes_are_not_logged(capsys):
    with make_client() as c:
        assert c.get("/health").status_code == 200 and c.get("/version").status_code == 200
    _, lines = read(capsys)
    assert events(lines, "http_request") == []


def test_unmatched_path_is_not_logged(capsys):
    with make_client() as c:
        assert c.get("/no/such/path-UNMATCHEDMARKER").status_code == 404
    raw, lines = read(capsys)
    [req] = events(lines, "http_request")
    assert req["route"] is None and req["path"] is None and req["status"] == 404
    assert "UNMATCHEDMARKER" not in raw


def test_unhandled_error_is_logged_as_500(capsys):
    class Broken:
        version, metadata = CHAMPION, {"feature_version": 2}

        def predict_proba(self, rows):
            raise RuntimeError("model exploded")

    with TestClient(create_app(Settings(model_dir=MODELS, replay_data_dir=FIXTURES)),
                    raise_server_exceptions=False) as c:
        c.app.state.runtime.bundle = Broken()
        assert c.post("/api/predict", json=STATE.features()).status_code == 500
    _, lines = read(capsys)
    [req] = events(lines, "http_request")
    assert req["status"] == 500 and req["level"] == "ERROR"
    assert events(lines, "prediction") == []


# --------------------------------------------------------------------------------------------------
# Nothing sensitive
# --------------------------------------------------------------------------------------------------

def test_query_strings_are_never_logged(capsys):
    with make_client() as c:
        assert c.get("/api/matches", params={"team": "QUERYMARKER", "season": 2019}).status_code == 200
    raw, lines = read(capsys)
    [req] = events(lines, "http_request")
    assert req["path"] == "/api/matches" and "?" not in raw and "QUERYMARKER" not in raw


def test_headers_and_bodies_are_never_logged(capsys):
    with make_client() as c:
        c.post("/api/predict", json=STATE.features(),
               headers={"Authorization": "Bearer HEADERMARKER", "Cookie": "session=COOKIEMARKER"})
    raw, _ = read(capsys)
    for marker in ("HEADERMARKER", "COOKIEMARKER", "runs_remaining", "required_run_rate"):
        assert marker not in raw


def test_simulated_live_cursor_and_session_id_are_never_logged(capsys, live_dir):
    mid = LIVE[0]
    with make_client(simulated_live_data_dir=live_dir, simulation_secret=SECRET) as c:
        started = c.post(f"{BASE}/{mid}/start").json()
        advanced = c.post(f"{BASE}/{mid}/advance", json={"cursor": started["cursor"]}).json()
        assert c.get(f"{BASE}/{mid}/state", params={"cursor": advanced["cursor"]}).status_code == 200
        assert c.get(f"{BASE}/{mid}/state", params={"cursor": "TAMPEREDMARKER"}).status_code == 400
    raw, lines = read(capsys)
    for secret_like in (started["cursor"], advanced["cursor"], started["session_id"], "TAMPEREDMARKER", SECRET):
        assert secret_like not in raw
    assert [r["path"] for r in events(lines, "http_request")] == [
        f"{BASE}/{mid}/start", f"{BASE}/{mid}/advance", f"{BASE}/{mid}/state", f"{BASE}/{mid}/state"]
    predictions = events(lines, "prediction")
    assert [p["prediction_type"] for p in predictions] == [
        "simulated_live_start", "simulated_live_advance", "simulated_live_state"]   # not the rejected one
    for p in predictions:
        assert p.keys() == PREDICTION_KEYS and p["match_id"] == mid and p["model_version"] == CHAMPION
    assert predictions[1]["win_probability"] == advanced["win_probability"]
    assert predictions[0]["teams"] == sorted(started["teams"])


# --------------------------------------------------------------------------------------------------
# Prediction events
# --------------------------------------------------------------------------------------------------

def test_predict_event_has_only_the_intended_fields(capsys):
    features = STATE.features()
    with make_client() as c:
        body = c.post("/api/predict", json=features).json()
    _, lines = read(capsys)
    [p] = events(lines, "prediction")
    [req] = events(lines, "http_request")
    assert p.keys() == PREDICTION_KEYS
    assert p["prediction_type"] == "predict" and p["match_id"] is None
    assert p["teams"] == sorted([features["batting_team"], features["bowling_team"]])
    assert p["venue"] == features["venue"]
    assert p["win_probability"] == body["win_probability"] and p["model_version"] == CHAMPION
    assert p["request_id"] == req["request_id"]          # the same request, also from the worker thread


def test_unknown_free_text_names_are_logged_as_other(capsys):
    features = {**STATE.features(), "batting_team": "Some New Franchise", "venue": "Backyard <script>"}
    with make_client() as c:
        assert c.post("/api/predict", json=features).status_code == 200
    raw, lines = read(capsys)
    [p] = events(lines, "prediction")
    assert OTHER in p["teams"] and STATE.features()["bowling_team"] in p["teams"] and p["venue"] == OTHER
    assert "Some New Franchise" not in raw and "Backyard" not in raw


def test_a_replay_is_one_event_not_one_per_ball(capsys):
    with make_client() as c:
        body = c.get("/api/matches/1082591/replay").json()
    _, lines = read(capsys)
    [served] = events(lines, "replay_served")
    assert served.keys() == REPLAY_KEYS
    assert served["prediction_type"] == "replay_timeline" and served["match_id"] == "1082591"
    assert served["teams"] == sorted([body["chasing_team"], body["defending_team"]])
    assert served["n_timeline_entries"] == len(body["timeline"]) > 100
    assert events(lines, "prediction") == []
    assert len(events(lines, "http_request")) == 1
