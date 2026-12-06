"""GET /version: build metadata from the environment, model and feature versions from the loaded bundle."""

from api_support import CHAMPION, make_client


def test_version_reports_the_loaded_bundle_and_null_build_metadata_when_unset(client, bundle):
    r = client.get("/version")
    assert r.status_code == 200
    assert r.json() == {"git_commit": None, "build_time": None, "model_version": bundle.version,
                        "feature_version": bundle.metadata["feature_version"]}
    assert bundle.version == CHAMPION and bundle.metadata["feature_version"] == 2


def test_version_reports_build_metadata_from_settings():
    with make_client(git_commit="3490afa", build_time="2026-12-06T10:00:00Z") as c:
        body = c.get("/version").json()
    assert (body["git_commit"], body["build_time"]) == ("3490afa", "2026-12-06T10:00:00Z")


def test_version_without_a_model(tmp_path):
    with make_client(model_dir=tmp_path) as c:
        r = c.get("/version")
    assert r.status_code == 200
    assert r.json() == {"git_commit": None, "build_time": None, "model_version": None, "feature_version": 2}
