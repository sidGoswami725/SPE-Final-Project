import pytest

pytest.importorskip("sklearn")
pytest.importorskip("fastapi")

from api_support import make_client  # noqa: E402


@pytest.fixture
def client():
    with make_client() as c:   # entering the context runs startup: model and match loading
        yield c


@pytest.fixture
def bundle(client):
    return client.app.state.runtime.bundle
