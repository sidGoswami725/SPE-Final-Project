"""GET /health, startup loading of the model and the matches, and their failure modes."""

import json
import shutil

import pytest

import app.main
from api_support import CHAMPION, FIXTURES, MODELS, make_client
from app.config import REPO_ROOT, Settings


def test_health_reports_the_loaded_model_and_matches(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "model_loaded": True, "model_version": CHAMPION, "feature_version": 2,
                        "model_error": None, "matches_loaded": 11, "data_error": None}


def test_model_is_loaded_once_at_startup_not_per_request(monkeypatch):
    calls = []
    real = app.main.load_champion
    monkeypatch.setattr(app.main, "load_champion", lambda d: calls.append(d) or real(d))
    with make_client() as c:
        for _ in range(2):
            c.post("/api/matches/1082591/replay/start")
            for _ in range(5):
                assert c.post("/api/matches/1082591/replay/next").status_code == 200
        c.get("/health")
    assert calls == [MODELS]


def test_missing_model_fails_readiness_but_matches_are_still_served(tmp_path):
    with make_client(model_dir=tmp_path / "no-models") as c:
        h = c.get("/health")
        assert h.status_code == 503
        body = h.json()
        assert body["status"] == "unavailable" and body["model_loaded"] is False and body["model_version"] is None
        assert "champion.json" in body["model_error"]
        assert c.get("/api/matches").json()["count"] == 11
        assert c.get("/api/matches/1082591").status_code == 200
        r = c.post("/api/matches/1082591/replay/start")
        assert r.status_code == 503 and r.json()["detail"].startswith("model not loaded")


@pytest.fixture
def models_copy(tmp_path):
    target = tmp_path / "models"
    shutil.copytree(MODELS, target)
    return target


def test_corrupted_model_file_is_refused(models_copy):
    model = models_copy / CHAMPION / "model.joblib"
    data = bytearray(model.read_bytes())
    data[-1] ^= 0xFF
    model.write_bytes(bytes(data))
    with make_client(model_dir=models_copy) as c:
        h = c.get("/health")
        assert h.status_code == 503 and "checksum" in h.json()["model_error"]


def test_incompatible_bundle_metadata_is_refused(models_copy):
    meta_path = models_copy / CHAMPION / "metadata.json"
    meta = json.loads(meta_path.read_text())
    meta["feature_version"] = 99
    meta_path.write_text(json.dumps(meta))
    with make_client(model_dir=models_copy) as c:
        h = c.get("/health")
        assert h.status_code == 503 and "feature_version" in h.json()["model_error"]


def test_model_version_pins_a_bundle(tmp_path):
    with make_client(model_version=CHAMPION) as c:
        assert c.get("/health").json()["model_version"] == CHAMPION
    with make_client(model_version="no-such-bundle") as c:
        h = c.get("/health")
        assert h.status_code == 503 and "not found" in h.json()["model_error"]
    with make_client(model_version=f"../models/{CHAMPION}") as c:
        h = c.get("/health")
        assert h.status_code == 503 and "bundle directory name" in h.json()["model_error"]


def test_missing_or_empty_data_directory_fails_readiness(tmp_path):
    with make_client(replay_data_dir=tmp_path / "missing") as c:
        h = c.get("/health").json()
        assert h["status"] == "unavailable" and h["model_loaded"] is True and "not found" in h["data_error"]
        assert c.get("/api/matches").json() == {"count": 0, "matches": []}
    with make_client(replay_data_dir=tmp_path) as c:
        h = c.get("/health")
        assert h.status_code == 503 and "no replayable matches" in h.json()["data_error"]


def test_unreadable_files_are_skipped_without_failing_startup(tmp_path):
    shutil.copy(FIXTURES / "1082591.json", tmp_path)
    (tmp_path / "broken.json").write_text("{")
    (tmp_path / "123.json").write_text("{}")
    with make_client(replay_data_dir=tmp_path) as c:
        assert c.get("/health").json()["matches_loaded"] == 1
        skipped = c.app.state.runtime.store.skipped
        assert set(skipped) == {"broken.json", "123.json"}
        assert all(reason.startswith("unreadable") for reason in skipped.values())


@pytest.mark.parametrize("year, reason", [(2026, "holdout split"), (2031, "outside the frozen splits")])
def test_holdout_and_unknown_seasons_are_not_served(tmp_path, year, reason):
    data = json.loads((FIXTURES / "1473453.json").read_text())
    data["info"]["dates"] = [f"{year}-04-01"]
    data["info"]["season"] = str(year)
    (tmp_path / "1473453.json").write_text(json.dumps(data))
    shutil.copy(FIXTURES / "1082591.json", tmp_path)
    with make_client(replay_data_dir=tmp_path) as c:
        assert [m["match_id"] for m in c.get("/api/matches").json()["matches"]] == ["1082591"]
        assert c.get("/api/matches/1473453").status_code == 404
        assert reason in c.app.state.runtime.store.skipped["1473453.json"]


def test_settings_come_from_the_environment(monkeypatch, tmp_path):
    for name in ("MODEL_DIR", "MODEL_VERSION", "REPLAY_DATA_DIR", "GIT_COMMIT", "BUILD_TIME"):
        monkeypatch.delenv(name, raising=False)
    assert Settings.from_env() == Settings(model_dir=REPO_ROOT / "models",
                                           replay_data_dir=REPO_ROOT / "data" / "raw" / "ipl_json")
    monkeypatch.setenv("MODEL_DIR", str(tmp_path / "m"))
    monkeypatch.setenv("MODEL_VERSION", CHAMPION)
    monkeypatch.setenv("REPLAY_DATA_DIR", str(tmp_path / "r"))
    monkeypatch.setenv("GIT_COMMIT", "abc1234")
    monkeypatch.setenv("BUILD_TIME", "2026-12-06T10:00:00Z")
    assert Settings.from_env() == Settings(model_dir=tmp_path / "m", replay_data_dir=tmp_path / "r",
                                           model_version=CHAMPION, git_commit="abc1234",
                                           build_time="2026-12-06T10:00:00Z")
    monkeypatch.setenv("GIT_COMMIT", "")                     # empty means unknown, never ""
    assert Settings.from_env().git_commit is None
