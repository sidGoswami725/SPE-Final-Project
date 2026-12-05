import pytest

from builders import FIXTURES
from ipl_core.parse import load_match


@pytest.fixture(scope="session")
def fixture_match():
    """Load a real Cricsheet fixture by match id (cached per session)."""
    cache = {}

    def load(match_id: str):
        if match_id not in cache:
            cache[match_id] = load_match(FIXTURES / f"{match_id}.json")
        return cache[match_id]

    return load
