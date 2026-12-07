"""Simulated Live: /api/simulated-live/... endpoints, leakage, the signed cursor and replica independence.

The tests build a small 2026 data set in a temporary directory: tracked fixtures re-dated to 2026 (so they
are in the 2026 split), one excluded match (a tie) re-dated too, and one untouched 2017 match that must not be
served. The real 2026 files are needed only by the last test, which is skipped without them.
"""

import base64
import json
import shutil
from dataclasses import replace

import pytest

from api_support import CHAMPION, FIXTURES, MODELS, REPLAYABLE, make_client
from app.config import REPO_ROOT, Settings
from app.replay import chase_steps
from app.schemas import ReplayTimeline
from app.simulation import final_position, frame, revealed_view
from ipl_core.states import match_states

SECRET = "simulated-live-test-secret-0123456789"
LIVE = ["1082591", "1175358", "1473453", "335994"]   # normal; absent hurt; retired out; 7-ball over
TIE = "1473469"
BASE = "/api/simulated-live"
SESSION_KEYS = {"session_id", "match_id", "data_source", "model_version", "teams", "position", "status", "cursor",
                "expires_at", "scoreboard", "first_innings", "target", "win_probability", "probability_source",
                "result"}


def redate(match_id: str, day: int) -> dict:
    data = json.loads((FIXTURES / f"{match_id}.json").read_text())
    data["info"]["dates"] = [f"2026-04-{day:02d}"]
    data["info"]["season"] = "2026"
    return data


@pytest.fixture(scope="module")
def live_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("live")
    for day, mid in enumerate(LIVE + [TIE], start=1):
        (d / f"{mid}.json").write_text(json.dumps(redate(mid, day)))
    shutil.copy(FIXTURES / "1359480.json", d / "1359480.json")   # 2023: not in the 2026 split
    return d


def live_client(live_dir, **overrides):
    return make_client(**{"simulated_live_data_dir": live_dir, "simulation_secret": SECRET, **overrides})


@pytest.fixture
def client(live_dir):
    with live_client(live_dir) as c:
        yield c


@pytest.fixture
def match(client):
    return lambda mid: client.app.state.runtime.live.store.matches[mid]


class Spy:
    """The real bundle, recording every predict_proba call (and optionally reporting another version)."""

    def __init__(self, bundle, version=None):
        self._bundle, self.version, self.calls = bundle, version or bundle.version, []

    def predict_proba(self, rows):
        rows = list(rows) if isinstance(rows, list) else [rows]
        self.calls.append(rows)
        return self._bundle.predict_proba(rows)


def start(c, mid):
    r = c.post(f"{BASE}/{mid}/start")
    assert r.status_code == 200, r.text
    return r.json()


def advance(c, mid, cursor):
    return c.post(f"{BASE}/{mid}/advance", json={"cursor": cursor})


def walk(c, mid):
    """Start a session and advance to the end. Returns every body, start included."""
    bodies = [start(c, mid)]
    while bodies[-1]["status"] != "finished":
        r = advance(c, mid, bodies[-1]["cursor"])
        assert r.status_code == 200, r.text
        bodies.append(r.json())
    return bodies


def historical_timeline(m, bundle):
    return ReplayTimeline.of(m, bundle.version, chase_steps(m, bundle)).model_dump(mode="json")["timeline"]


def forge(c, cursor_token, **changes):
    codec = c.app.state.runtime.live.codec
    return codec.encode(replace(codec.decode(cursor_token), **changes))


# --- listing --------------------------------------------------------------------------------------

def test_lists_the_usable_2026_matches_with_pre_match_facts_only(client):
    r = client.get(f"{BASE}/matches")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"data_source", "count", "model_version", "dataset_checksum", "matches"}
    assert body["data_source"] == "simulated_live" and body["model_version"] == CHAMPION
    assert body["dataset_checksum"].startswith("sha256:") and len(body["dataset_checksum"]) == 71
    assert body["count"] == len(LIVE) and [m["match_id"] for m in body["matches"]] == LIVE   # date order
    for m in body["matches"]:
        assert set(m) == {"match_id", "date", "season", "venue", "city", "teams"}
        assert m["season"] == 2026 and m["teams"] == sorted(m["teams"])
    ids = {m["match_id"] for m in body["matches"]}
    assert TIE not in ids and "1359480" not in ids                       # excluded; not 2026


def test_historical_replay_is_unchanged_and_never_serves_2026(live_dir):
    with live_client(live_dir, replay_data_dir=live_dir) as c:   # the same files for both sections
        assert [m["match_id"] for m in c.get("/api/matches").json()["matches"]] == ["1359480"]
        for mid in LIVE:
            assert c.get(f"/api/matches/{mid}").status_code == 404
            assert c.get(f"/api/matches/{mid}/replay").status_code == 404
    with live_client(live_dir) as c:
        assert c.get("/api/matches").json()["count"] == len(REPLAYABLE)


# --- one session, end to end -----------------------------------------------------------------------

def test_start_reveals_nothing(client):
    body = start(client, "1082591")
    assert set(body) == SESSION_KEYS | {"entry"}
    assert (body["position"], body["status"], body["entry"]) == (0, "pre_match", None)
    for key in ("scoreboard", "first_innings", "target", "win_probability", "probability_source", "result"):
        assert body[key] is None
    assert body["model_version"] == CHAMPION and body["teams"] == sorted(body["teams"])
    assert body["cursor"].startswith("v1.") and body["expires_at"].endswith("Z")


def test_advance_reveals_one_first_innings_delivery(client, match, bundle):
    body = advance(client, "1082591", start(client, "1082591")["cursor"]).json()
    m = match("1082591")
    assert (body["position"], body["status"]) == (1, "first_innings")
    assert body["entry"] == historical_timeline(m, bundle)[0]
    assert body["target"] is None and body["win_probability"] is None and body["result"] is None
    assert body["scoreboard"]["innings"] == 1 and body["scoreboard"]["batting_team"] == m.defending_team


@pytest.mark.parametrize("mid", LIVE)
def test_a_full_simulation_equals_the_historical_timeline_entry_by_entry(client, match, bundle, mid):
    m = match(mid)
    bodies = walk(client, mid)
    timeline = historical_timeline(m, bundle)
    n1 = len(m.innings[0].deliveries)
    assert [b["entry"] for b in bodies[1:]] == timeline                  # every entry, in order, nothing extra
    assert [b["position"] for b in bodies] == list(range(len(bodies)))
    for b in bodies[1:n1 + 1]:                                           # first innings
        assert b["status"] == "first_innings" and b["target"] is None and b["win_probability"] is None
        assert b["first_innings"] is None and b["result"] is None and b["entry"]["kind"] == "delivery"
    brk = bodies[n1 + 1]                                                 # the target appears here, not before
    assert brk["status"] == "innings_break" and brk["entry"] == {"seq": n1 + 1, "kind": "innings_break",
                                                                  "innings": None, "target": m.target,
                                                                  "state": None, "win_probability": None}
    assert brk["target"] == m.target and brk["first_innings"]["runs"] == m.innings[0].runs
    chase_start = bodies[n1 + 2]
    assert chase_start["status"] == "chase" and chase_start["entry"]["kind"] == "chase_start"
    assert chase_start["probability_source"] == "model"
    for b in bodies[n1 + 2:-1]:
        assert b["status"] == "chase" and b["result"] is None and 0 < b["win_probability"] < 1
    last = bodies[-1]
    won = m.winner == m.chasing_team
    assert last["status"] == "finished" and last["win_probability"] == (1.0 if won else 0.0)
    assert last["probability_source"] == "terminal" and last["entry"]["outcome"] == ("chase_won" if won else "chase_lost")
    assert last["result"] == {"outcome": "chase_won" if won else "chase_lost", "winner": m.winner, "win_by": m.win_by}
    assert last["position"] == final_position(m)
    r = advance(client, mid, last["cursor"])
    assert r.status_code == 409 and "finished" in r.json()["detail"]


def test_chase_probabilities_are_the_model_interface_on_each_state(client, match, bundle):
    m = match("1175358")
    states = match_states(m)
    chase = [b for b in walk(client, "1175358") if b["status"] in ("chase", "finished")]
    assert len(chase) == len(states)
    for b, s in zip(chase, states):
        expected = (1.0 if s.outcome == "chase_won" else 0.0) if s.is_terminal else bundle.predict_proba(s)[0]
        assert b["win_probability"] == expected
        assert b["scoreboard"] == {"innings": 2, "batting_team": m.chasing_team, "bowling_team": m.defending_team,
                                   "runs": s.runs, "wickets": s.wickets_fallen, "legal_balls": s.legal_balls_bowled,
                                   "overs": f"{s.legal_balls_bowled // 6}.{s.legal_balls_bowled % 6}"}


def test_state_returns_exactly_what_has_been_revealed(client):
    bodies = walk(client, "1473453")
    for b in bodies[:: max(1, len(bodies) // 12)] + [bodies[-1]]:
        r = client.get(f"{BASE}/1473453/state", params={"cursor": b["cursor"]})
        assert r.status_code == 200
        s = r.json()
        assert set(s) == SESSION_KEYS | {"entries"}
        assert s["entries"] == [x["entry"] for x in bodies[1:b["position"] + 1]]
        assert {k: s[k] for k in SESSION_KEYS} == {k: b[k] for k in SESSION_KEYS}   # same cursor back, same facts


# --- leakage ---------------------------------------------------------------------------------------

def without_future(m, k):
    """The match as a different, independent construction of 'what is known after k entries', with the
    future replaced by poison: a fake winner, margin and target, and no later deliveries."""
    n1 = len(m.innings[0].deliveries)
    poison = dict(winner="POISON", win_by={"runs": 999})
    if k <= n1:
        fake_chase = replace(m.innings[1], deliveries=())
        return replace(m, innings=(replace(m.innings[0], deliveries=m.innings[0].deliveries[:k]), fake_chase),
                       target=999, **poison)
    if k == final_position(m):
        return m
    chase = replace(m.innings[1], deliveries=m.innings[1].deliveries[:max(0, k - n1 - 2)])
    return replace(m, innings=(m.innings[0], chase), **poison)


@pytest.mark.parametrize("mid", LIVE)
def test_no_frame_depends_on_anything_after_its_position(client, match, bundle, mid):
    m = match(mid)
    for k in range(final_position(m) + 1):
        for history in (False, True):
            assert frame(m, k, bundle, history=history) == frame(without_future(m, k), k, bundle, history=history), k


@pytest.mark.parametrize("mid", LIVE)
def test_the_revealed_view_holds_no_future(match, mid):
    m = match(mid)
    n1, last = len(m.innings[0].deliveries), final_position(match(mid))
    for k in range(last + 1):
        v = revealed_view(m, k)
        if k <= n1:
            assert len(v.innings) == 1 and len(v.innings[0].deliveries) == k and v.target is None
        else:
            assert len(v.innings[1].deliveries) == max(0, k - n1 - 2) and v.target == m.target
        assert (v.winner is None and v.win_by == {}) == (k < last)
        assert v.super_overs == () and v.warnings == ()


def test_first_innings_responses_never_mention_the_target_or_result(client, match):
    m = match("1082591")
    n1 = len(m.innings[0].deliveries)
    bodies = walk(client, "1082591")[: n1 + 1]
    for b in bodies:
        text = json.dumps(b)
        assert b["target"] is None and b["result"] is None and '"innings_break"' not in text
        assert '"win_by"' not in text and '"winner"' not in text and '"outcome": "chase' not in text
        assert all(k not in b for k in ("total", "length", "total_steps", "remaining_entries"))
    state = client.get(f"{BASE}/1082591/state", params={"cursor": bodies[-1]["cursor"]}).json()
    assert all(e["kind"] == "delivery" and e["innings"] == 1 for e in state["entries"])
    assert state["target"] is None


def test_the_model_sees_only_revealed_undecided_states(client, match, bundle):
    spy = Spy(bundle)
    client.app.state.runtime.bundle = spy
    m = match("1082591")
    n1 = len(m.innings[0].deliveries)
    bodies = [start(client, "1082591")]
    assert spy.calls == []
    while bodies[-1]["status"] != "finished":
        before = len(spy.calls)
        bodies.append(advance(client, "1082591", bodies[-1]["cursor"]).json())
        made = spy.calls[before:]
        b = bodies[-1]
        if b["status"] in ("first_innings", "innings_break", "finished"):
            assert made == [], b["position"]                   # no first-innings, break or terminal call
        else:
            assert len(made) == 1 and len(made[0]) == 1        # exactly one undecided state per chase step
            s = made[0][0]
            assert s.state_index == b["position"] - n1 - 2 and not s.is_terminal
    assert len(spy.calls) == len(match_states(m)) - 1           # every undecided chase state, once


# --- determinism, sessions and replicas ------------------------------------------------------------

def test_the_same_cursor_gives_the_same_response(client):
    s = start(client, "335994")
    cursor = s["cursor"]
    for _ in range(140):                                        # into the chase
        cursor = advance(client, "335994", cursor).json()["cursor"]
    a, b = advance(client, "335994", cursor), advance(client, "335994", cursor)
    assert a.status_code == b.status_code == 200 and a.json() == b.json()
    g1 = client.get(f"{BASE}/335994/state", params={"cursor": cursor}).json()
    g2 = client.get(f"{BASE}/335994/state", params={"cursor": cursor}).json()
    assert g1 == g2 and g1["position"] == 140


def test_sessions_are_independent(client):
    a, b = start(client, "1082591"), start(client, "1082591")
    assert a["session_id"] != b["session_id"]
    a1 = advance(client, "1082591", a["cursor"]).json()
    for _ in range(3):
        b = advance(client, "1082591", b["cursor"]).json()
    assert a1["position"] == 1 and b["position"] == 3
    assert advance(client, "1082591", a1["cursor"]).json()["position"] == 2


def test_independent_app_instances_continue_each_others_sessions(live_dir):
    """Two separately created apps (two replicas) sharing the secret, model and data: alternating requests
    between them gives exactly the responses of one instance. Nothing is kept between requests."""
    with live_client(live_dir) as one:
        single = walk(one, "1473453")
    with live_client(live_dir) as a, live_client(live_dir) as b:
        assert a.app.state.runtime is not b.app.state.runtime
        bodies = [start(a, "1473453")]
        replicas = [b, a]
        while bodies[-1]["status"] != "finished":
            r = advance(replicas[len(bodies) % 2], "1473453", bodies[-1]["cursor"])
            assert r.status_code == 200
            bodies.append(r.json())
    strip = lambda x: {k: v for k, v in x.items() if k not in ("session_id", "cursor", "expires_at")}  # noqa: E731
    assert [strip(x) for x in bodies] == [strip(x) for x in single]
    with live_client(live_dir) as fresh:                       # a replica started after the session began
        r = fresh.get(f"{BASE}/1473453/state", params={"cursor": bodies[50]["cursor"]})
        assert r.status_code == 200 and r.json()["position"] == 50


def test_no_session_registry_is_kept(client):
    runtime = client.app.state.runtime
    before = dict(vars(runtime))
    walk(client, "1082591")
    assert dict(vars(runtime)) == before


# --- cursor errors ---------------------------------------------------------------------------------

def test_tampered_cursors_are_400(client):
    cursor = start(client, "1082591")["cursor"]
    v, payload, sig = cursor.split(".")
    data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    data["pos"] = 200                                           # try to skip ahead
    skipped = base64.urlsafe_b64encode(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).rstrip(b"=")
    for bad in (f"{v}.{skipped.decode()}.{sig}", cursor[:-3] + "AAA", "not-a-cursor", "v1.e30.AAAA"):
        r = advance(client, "1082591", bad)
        assert r.status_code == 400, bad
        assert client.get(f"{BASE}/1082591/state", params={"cursor": bad}).status_code == 400


def test_a_cursor_signed_with_another_secret_is_400(live_dir):
    with live_client(live_dir, simulation_secret="another-secret-of-sufficient-length-42") as other:
        cursor = start(other, "1082591")["cursor"]
    with live_client(live_dir) as c:
        assert advance(c, "1082591", cursor).status_code == 400


def test_a_cursor_for_another_match_is_400(client):
    cursor = start(client, "1082591")["cursor"]
    r = advance(client, "1175358", cursor)
    assert r.status_code == 400 and "different match" in r.json()["detail"]
    assert client.get(f"{BASE}/1175358/state", params={"cursor": cursor}).status_code == 400


def test_expired_cursor_is_410(client):
    cursor = forge(client, start(client, "1082591")["cursor"], exp=1_000_000_000)   # 2001
    for r in (advance(client, "1082591", cursor), client.get(f"{BASE}/1082591/state", params={"cursor": cursor})):
        assert r.status_code == 410 and "expired" in r.json()["detail"]


def test_a_changed_model_version_is_409(client, bundle):
    cursor = start(client, "1082591")["cursor"]
    client.app.state.runtime.bundle = Spy(bundle, version="20270101-lr-000000000000")   # a rolling update
    r = advance(client, "1082591", cursor)
    assert r.status_code == 409 and "model changed" in r.json()["detail"]
    assert client.get(f"{BASE}/1082591/state", params={"cursor": cursor}).status_code == 409


def test_a_changed_dataset_is_409(live_dir, tmp_path):
    with live_client(live_dir) as c:
        cursor = start(c, "1082591")["cursor"]
    changed = tmp_path / "changed"
    shutil.copytree(live_dir, changed)
    (changed / "335994.json").unlink()                          # a replica with different files
    with live_client(changed) as c:
        r = advance(c, "1082591", cursor)
        assert r.status_code == 409 and "data changed" in r.json()["detail"]


def test_a_signed_position_past_the_end_is_400(client, match):
    cursor = forge(client, start(client, "1082591")["cursor"], pos=final_position(match("1082591")) + 1)
    assert advance(client, "1082591", cursor).status_code == 400


def test_missing_or_malformed_cursor_is_422(client):
    assert client.post(f"{BASE}/1082591/advance", json={}).status_code == 422
    assert client.post(f"{BASE}/1082591/advance", json={"cursor": 5}).status_code == 422
    assert client.post(f"{BASE}/1082591/advance", json={"cursor": "x", "pos": 9}).status_code == 422
    assert client.get(f"{BASE}/1082591/state").status_code == 422


# --- other errors ----------------------------------------------------------------------------------

@pytest.mark.parametrize("mid", ["999999", TIE, "1359480"])         # unknown; excluded tie; not 2026
def test_unknown_match_is_404(client, mid):
    cursor = start(client, "1082591")["cursor"]
    assert client.post(f"{BASE}/{mid}/start").status_code == 404
    assert advance(client, mid, cursor).status_code == 404
    assert client.get(f"{BASE}/{mid}/state", params={"cursor": cursor}).status_code == 404
    assert client.post(f"{BASE}/abc/start").status_code == 422


def test_model_unavailable_is_503(live_dir, tmp_path):
    with live_client(live_dir) as c:
        cursor = start(c, "1082591")["cursor"]
    with live_client(live_dir, model_dir=tmp_path / "no-models") as c:
        listing = c.get(f"{BASE}/matches")
        assert listing.status_code == 200 and listing.json()["model_version"] is None
        for r in (c.post(f"{BASE}/1082591/start"), advance(c, "1082591", cursor),
                  c.get(f"{BASE}/1082591/state", params={"cursor": cursor})):
            assert r.status_code == 503 and r.json()["detail"].startswith("model not loaded")


@pytest.mark.parametrize("overrides, message", [
    ({"simulation_secret": None}, "SIMULATION_SECRET is not set"),
    ({"simulation_secret": "too-short"}, "at least 32 characters"),
    ({"simulated_live_data_dir": None}, "SIMULATED_LIVE_DATA_DIR is not configured"),
    ({"simulation_ttl_seconds": "six hours"}, "SIMULATION_TTL_SECONDS"),
    ({"simulation_ttl_seconds": 0}, "SIMULATION_TTL_SECONDS"),
    ({"simulated_live_dataset_sha256": "sha256:" + "0" * 64}, "differs from SIMULATED_LIVE_DATASET_SHA256"),
])
def test_bad_configuration_disables_simulated_live_only(live_dir, overrides, message):
    with live_client(live_dir, **overrides) as c:
        for r in (c.get(f"{BASE}/matches"), c.post(f"{BASE}/1082591/start"),
                  advance(c, "1082591", "v1.x.y"), c.get(f"{BASE}/1082591/state", params={"cursor": "v1.x.y"})):
            assert r.status_code == 503 and message in r.json()["detail"]
        assert c.get("/health").status_code == 200                   # Historical Replay keeps working
        assert c.get("/api/matches").json()["count"] == len(REPLAYABLE)


LOAD_FAILED = "simulated live unavailable: simulated-live data could not be loaded (see server log)"


def test_missing_data_directory_is_503(tmp_path, caplog):
    with caplog.at_level("ERROR"), live_client(tmp_path / "nowhere") as c:
        r = c.get(f"{BASE}/matches")
        assert r.status_code == 503 and r.json()["detail"] == LOAD_FAILED       # generic: no path, no internals
        assert str(tmp_path) not in r.text
    assert "Traceback" in caplog.text and str(tmp_path / "nowhere") in caplog.text   # details stay in the log
    (tmp_path / "empty").mkdir()
    with caplog.at_level("ERROR"), live_client(tmp_path / "empty") as c:
        r = c.get(f"{BASE}/matches")
        assert r.json()["detail"] == "simulated live unavailable: no usable 2026 matches in the simulated-live data directory"
        assert str(tmp_path) not in r.text
    assert str(tmp_path / "empty") in caplog.text


def test_a_pinned_checksum_that_matches_is_accepted(live_dir):
    with live_client(live_dir) as c:
        checksum = c.get(f"{BASE}/matches").json()["dataset_checksum"]
    with live_client(live_dir, simulated_live_dataset_sha256=checksum) as c:
        assert c.get(f"{BASE}/matches").status_code == 200


def test_the_secret_is_never_shown(live_dir, caplog):
    settings = Settings(model_dir=MODELS, replay_data_dir=FIXTURES, simulated_live_data_dir=live_dir,
                        simulation_secret=SECRET)
    assert SECRET not in repr(settings)
    with caplog.at_level("DEBUG"), live_client(live_dir) as c:
        bodies = walk(c, "1082591")[:3]
        assert all(SECRET not in json.dumps(b) for b in bodies)
    assert SECRET not in caplog.text
    with live_client(live_dir, simulation_secret="not-long-enough-xyz") as c:
        assert "not-long-enough-xyz" not in c.get(f"{BASE}/matches").json()["detail"]


def test_settings_read_simulated_live_from_the_environment(monkeypatch, live_dir):
    monkeypatch.setenv("SIMULATED_LIVE_DATA_DIR", str(live_dir))
    monkeypatch.setenv("SIMULATION_SECRET", SECRET)
    monkeypatch.setenv("SIMULATION_TTL_SECONDS", "600")
    monkeypatch.setenv("SIMULATED_LIVE_DATASET_SHA256", "sha256:abc")
    s = Settings.from_env()
    assert (s.simulated_live_data_dir, s.simulation_secret, s.simulation_ttl_seconds,
            s.simulated_live_dataset_sha256) == (live_dir, SECRET, 600, "sha256:abc")
    monkeypatch.setenv("SIMULATION_TTL_SECONDS", "ten")
    assert Settings.from_env().simulation_ttl_seconds == "ten"     # reported as a configuration error
    for name in ("SIMULATED_LIVE_DATA_DIR", "SIMULATION_SECRET", "SIMULATION_TTL_SECONDS"):
        monkeypatch.delenv(name)
    s = Settings.from_env()
    assert s.simulated_live_data_dir is None and s.simulation_secret is None and s.simulation_ttl_seconds == 21600


def test_ttl_sets_the_session_expiry(live_dir):
    with live_client(live_dir, simulation_ttl_seconds=60) as c:
        body = start(c, "1082591")
        exp = c.app.state.runtime.live.codec.decode(body["cursor"]).exp
        cursor = body["cursor"]
        for _ in range(3):                                        # the expiry never moves
            cursor = advance(c, "1082591", cursor).json()["cursor"]
            assert c.app.state.runtime.live.codec.decode(cursor).exp == exp


# --- the real 2026 season (training machine only) ------------------------------------------------

RAW = REPO_ROOT / "data" / "raw" / "ipl_json"


@pytest.mark.skipif(not (RAW / "1527674.json").is_file(), reason="needs the gitignored 2026 Cricsheet files")
def test_the_real_2026_season():
    with live_client(RAW) as c:
        body = c.get(f"{BASE}/matches").json()
        assert body["count"] == 70
        ids = {m["match_id"] for m in body["matches"]}
        assert not ids & {"1527685", "1527686", "1529281", "1529293"}   # the four M8.2 exclusions
        assert body["dataset_checksum"] == "sha256:f542bfd6ad0e59168073701f66344e38299645d4c778a4116f9bc6f2c212cc59"
        m = c.app.state.runtime.live.store.matches["1527674"]
        bodies = walk(c, "1527674")
        assert [b["entry"] for b in bodies[1:]] == historical_timeline(m, c.app.state.runtime.bundle)


# --- regressions (M8.3 review: B1-B3) -----------------------------------------------------------------

def test_non_ascii_cursors_are_400_without_a_traceback(client, caplog):
    sig = start(client, "1082591")["cursor"].split(".")[2]
    with caplog.at_level("ERROR"):
        for bad in (f"v1.é.{sig}", "v1.é.AAAA", "v1.eyJ9☃." + sig):
            r = advance(client, "1082591", bad)         # TestClient re-raises any unhandled server exception
            assert r.status_code == 400, bad
            assert client.get(f"{BASE}/1082591/state", params={"cursor": bad}).status_code == 400
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


def test_a_non_numeric_file_name_is_skipped(live_dir, tmp_path):
    d = tmp_path / "live"
    shutil.copytree(live_dir, d)
    shutil.copy(d / "1082591.json", d / "extra-match.json")   # usable 2026 data under an id no URL can name
    with live_client(d) as c, live_client(live_dir) as ref:
        body = c.get(f"{BASE}/matches").json()
        assert [m["match_id"] for m in body["matches"]] == LIVE
        assert body["dataset_checksum"] == ref.get(f"{BASE}/matches").json()["dataset_checksum"]
        assert c.get("/health").status_code == 200 and c.get("/api/matches").json()["count"] == len(REPLAYABLE)
        assert walk(c, "1082591")[-1]["status"] == "finished"


def test_unexpected_data_errors_disable_simulated_live_only(live_dir, monkeypatch, caplog):
    def broken(directory):
        raise RuntimeError(f"unexpected file in {directory}")
    monkeypatch.setattr("app.simulated_live.LiveStore.load", broken)
    with caplog.at_level("ERROR"), live_client(live_dir) as c:
        r = c.get(f"{BASE}/matches")
        assert r.status_code == 503 and r.json()["detail"] == LOAD_FAILED
        assert "unexpected file" not in r.text and str(live_dir) not in r.text
        assert c.get("/health").status_code == 200 and c.get("/api/matches").json()["count"] == len(REPLAYABLE)
    failures = [rec for rec in caplog.records if rec.exc_info]
    assert failures and "RuntimeError: unexpected file" in caplog.text and "Traceback" in caplog.text


def test_a_corrupted_numeric_match_file_disables_simulated_live_only(live_dir, tmp_path, caplog):
    d = tmp_path / "live"
    shutil.copytree(live_dir, d)
    (d / "1175358.json").write_text('{"info": {"dates": ["2026-04-02"]}, "innings": [ truncated')
    with caplog.at_level("ERROR"), live_client(d) as c:
        r = c.get(f"{BASE}/matches")
        assert r.status_code == 503 and r.json()["detail"] == LOAD_FAILED       # fail closed, not 3 of 4 matches
        assert c.post(f"{BASE}/1082591/start").status_code == 503
        assert c.get("/health").status_code == 200 and c.get("/api/matches").json()["count"] == len(REPLAYABLE)
    assert "unreadable match file(s)" in caplog.text and "1175358.json" in caplog.text and "Traceback" in caplog.text


def test_final_positions_are_computed_once_at_load(client, match):
    store = client.app.state.runtime.live.store
    assert store.final_positions == {mid: final_position(match(mid)) for mid in LIVE}


def test_requests_never_walk_unrevealed_deliveries(client, match, monkeypatch):
    """The request path uses the stored final position, and match_states only ever sees revealed deliveries:
    request-time work does not depend on how long the rest of the match is."""
    import app.simulation as sim
    monkeypatch.setattr(sim, "final_position", lambda m: pytest.fail("final_position called during a request"))
    seen = []
    real = sim.match_states
    monkeypatch.setattr(sim, "match_states", lambda m: seen.append(len(m.innings[1].deliveries)) or real(m))
    m = match("1175358")
    n1 = len(m.innings[0].deliveries)
    bodies = [start(client, "1175358")]
    while bodies[-1]["status"] != "finished":
        seen.clear()
        bodies.append(advance(client, "1175358", bodies[-1]["cursor"]).json())
        revealed = max(0, bodies[-1]["position"] - n1 - 2)
        assert all(n <= revealed for n in seen), (bodies[-1]["position"], seen)
    seen.clear()
    state = client.get(f"{BASE}/1175358/state", params={"cursor": bodies[-1]["cursor"]})
    assert state.status_code == 200 and all(n <= len(m.innings[1].deliveries) for n in seen)
