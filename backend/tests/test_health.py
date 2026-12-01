import socket

from fastapi.testclient import TestClient

from app.main import SERVICE_NAME, app

client = TestClient(app)


def test_health_returns_ok():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_version_reports_build_metadata_from_environment(monkeypatch):
    monkeypatch.setenv("GIT_COMMIT", "0123456789abcdef0123456789abcdef01234567")
    monkeypatch.setenv("BUILD_TIME", "2026-11-28T12:00:00Z")
    monkeypatch.setattr("app.main.socket.gethostname", lambda: "ipl-backend-test-pod")

    response = client.get("/version")

    assert response.status_code == 200
    assert response.json() == {
        "service": SERVICE_NAME,
        "git_commit": "0123456789abcdef0123456789abcdef01234567",
        "build_time": "2026-11-28T12:00:00Z",
        "instance": "ipl-backend-test-pod",
    }


def test_version_falls_back_to_unknown_when_metadata_missing(monkeypatch):
    monkeypatch.delenv("GIT_COMMIT", raising=False)
    monkeypatch.delenv("BUILD_TIME", raising=False)

    response = client.get("/version")

    assert response.status_code == 200
    body = response.json()
    assert body["git_commit"] == "unknown"
    assert body["build_time"] == "unknown"


def test_version_instance_is_the_serving_host():
    # Without patching, `instance` is the real hostname (the pod name in Kubernetes).
    response = client.get("/version")

    assert response.status_code == 200
    instance = response.json()["instance"]
    assert instance == socket.gethostname()
    assert instance != ""
