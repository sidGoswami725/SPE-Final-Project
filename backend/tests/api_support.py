"""Shared test helpers (kept out of conftest.py so that `import` never picks up another suite's conftest).

The tests run the app in-process with FastAPI's TestClient: no server to start. They use the tracked
Cricsheet fixtures (data/fixtures/cricsheet: 11 replayable matches, 6 excluded) and the real model bundle in
models/, so they do not need the raw snapshot in data/raw/.
"""

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from fastapi.testclient import TestClient  # noqa: E402

from app.config import REPO_ROOT, Settings  # noqa: E402
from app.main import create_app  # noqa: E402

FIXTURES = REPO_ROOT / "data" / "fixtures" / "cricsheet"
MODELS = REPO_ROOT / "models"
CHAMPION = "20261205-lr-3c091d5c8cc8"

REPLAYABLE = {"1082591", "1175358", "1304080", "1359480", "1473453", "335988", "335994", "336015",
              "419155", "729309", "734039"}
EXCLUDED = {"1216517": "tie", "1359519": "no_result", "1426298": "reduced_overs", "1473469": "tie",
            "1473481": "no_result", "980943": "dls_or_revised_target"}


def make_client(**overrides) -> TestClient:
    """A client for an app with test settings; use it as a context manager so startup runs."""
    settings = Settings(**{"model_dir": MODELS, "replay_data_dir": FIXTURES, **overrides})
    return TestClient(create_app(settings))
