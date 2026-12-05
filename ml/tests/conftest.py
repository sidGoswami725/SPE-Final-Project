import sys
from pathlib import Path

# ml/ holds standalone scripts, not a package: make them importable in tests.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def pytest_configure(config):
    config.addinivalue_line("markers", "snapshot: needs the recorded Cricsheet snapshot in data/raw/")
