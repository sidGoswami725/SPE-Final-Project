"""Model bundles (ipl_core.model): loading, validation before unpickling, prediction input checks.

Uses the packaged M4 bundle tracked in models/. Needs the model dependencies (ipl_core[model]).
"""

import json
import math
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("sklearn")
pytest.importorskip("pandas")
joblib = pytest.importorskip("joblib")

from builders import FIXTURES, REPO_ROOT  # noqa: E402
from ipl_core import FEATURE_COLUMNS  # noqa: E402
from ipl_core.model import (Bundle, BundleCorrupt, BundleNotFound, IncompatibleBundle, load_bundle,  # noqa: E402
                            load_champion)
from ipl_core.parse import load_match  # noqa: E402
from ipl_core.states import match_states  # noqa: E402

MODELS = REPO_ROOT / "models"
VERSION = "20261205-lr-3c091d5c8cc8"
SHA256 = "sha256:3c091d5c8cc8a1011044a0815f3f0f4ca5e4d193a59c340567165cf15b59576a"
HEAVY = ("numpy", "pandas", "sklearn", "scipy", "joblib", "xgboost")


@pytest.fixture(scope="module")
def bundle():
    return load_bundle(MODELS / VERSION)


@pytest.fixture(scope="module")
def states():
    return match_states(load_match(FIXTURES / "1082591.json"))


@pytest.fixture
def copy(tmp_path):
    """A writable copy of the real bundle."""
    target = tmp_path / VERSION
    shutil.copytree(MODELS / VERSION, target)
    return target


def edit_metadata(path, **changes):
    meta = json.loads((path / "metadata.json").read_text())
    meta.update(changes)
    (path / "metadata.json").write_text(json.dumps(meta))
    return meta


def row(**changes):
    base = {"runs_remaining": 150, "balls_remaining": 90, "wickets_remaining": 8, "current_run_rate": 8.0,
            "required_run_rate": 10.0, "batting_team": "Mumbai Indians", "bowling_team": "Chennai Super Kings",
            "venue": "Wankhede Stadium, Mumbai", "season": 2022}
    base.update(changes)
    return base


# --- loading ----------------------------------------------------------------------------------------

def test_packaged_m4_bundle_loads_with_its_metadata(bundle):
    assert isinstance(bundle, Bundle)
    assert (bundle.version, bundle.algorithm) == (VERSION, "logistic_regression")
    assert bundle.feature_columns == FEATURE_COLUMNS
    m = bundle.metadata
    assert m["model_sha256"] == SHA256 and m["feature_version"] == 2
    assert m["training"]["seasons"] == [2008, 2022] and m["base_rate"]["training_matches"] == 906
    assert "xgboost" not in m["libraries"]["required"]
    assert m["historical_m4_results"]["test_evaluated_model_sha256"] == SHA256
    assert VERSION in repr(bundle) and "historical" not in repr(bundle)


def test_champion_pointer_names_the_packaged_bundle(bundle):
    champion = load_champion(MODELS)
    assert champion.version == bundle.version == json.loads((MODELS / "champion.json").read_text())["version"]


def test_importing_ipl_core_and_the_model_module_loads_no_ml_library():
    code = ("import sys, ipl_core, ipl_core.model, ipl_core.states, ipl_core.parse; "
            f"print([m for m in {HEAVY!r} if m in sys.modules])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "[]"


def test_loading_the_logistic_regression_bundle_does_not_import_xgboost():
    code = (f"import sys; from ipl_core.model import load_bundle; load_bundle({str(MODELS / VERSION)!r}); "
            "print('xgboost' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "False"


# --- prediction -------------------------------------------------------------------------------------

def test_single_row_returns_one_probability(bundle):
    [p] = bundle.predict_proba(row())
    assert isinstance(p, float) and 0.0 < p < 1.0


def test_multiple_rows_from_match_states_and_dicts_agree(bundle, states):
    live = [s for s in states if not s.is_terminal]
    from_states = bundle.predict_proba(live)
    from_dicts = bundle.predict_proba([s.features() for s in live])
    assert len(from_states) == len(live) == len(states) - 1 == 123   # state 0 + 122 deliveries; the 123rd decides
    assert from_states == from_dicts
    assert all(math.isfinite(p) and 0.0 < p < 1.0 for p in from_states)


def test_key_order_does_not_matter_and_unseen_categories_are_accepted(bundle):
    shuffled = dict(reversed(list(row().items())))
    assert bundle.predict_proba(shuffled) == bundle.predict_proba(row())
    [p] = bundle.predict_proba(row(venue="A ground never seen in training", batting_team="New Franchise"))
    assert 0.0 < p < 1.0


def test_predictions_follow_cricket_sense(bundle):
    easy, hard = bundle.predict_proba([row(runs_remaining=10, required_run_rate=0.67),
                                       row(runs_remaining=250, required_run_rate=16.67)])
    assert easy > 0.9 and hard < 0.1


@pytest.mark.parametrize("changes", [
    {"runs_remaining": 0}, {"runs_remaining": -3}, {"balls_remaining": 0}, {"wickets_remaining": 0},
])
def test_terminal_states_are_refused(bundle, changes):
    with pytest.raises(ValueError, match="terminal state"):
        bundle.predict_proba(row(**changes))


def test_terminal_match_state_is_refused(bundle, states):
    assert states[-1].is_terminal
    with pytest.raises(ValueError, match="terminal"):
        bundle.predict_proba(states)


@pytest.mark.parametrize("bad, message", [
    ({k: v for k, v in row().items() if k != "venue"}, r"missing \['venue'\]"),
    ({**row(), "target": 200}, r"unexpected \['target'\]"),
    (row(runs_remaining=12.5), "runs_remaining must be an integer"),
    (row(season="2022"), "season must be an integer"),
    (row(wickets_remaining=True), "wickets_remaining must be an integer"),
    (row(required_run_rate=None), "required_run_rate must be a finite number"),
    (row(current_run_rate=float("nan")), "current_run_rate must be a finite number"),
    (row(required_run_rate=float("inf")), "required_run_rate must be a finite number"),
    (row(current_run_rate=-1.0), "current_run_rate must be a finite number"),
    (row(venue=""), "venue must be a non-empty string"),
    (row(bowling_team=None), "bowling_team must be a non-empty string"),
    (row(balls_remaining=121), "balls_remaining must be <= 120"),
    (row(wickets_remaining=11), "wickets_remaining <= 10"),
])
def test_malformed_rows_are_refused(bundle, bad, message):
    with pytest.raises(ValueError, match=message):
        bundle.predict_proba(bad)


@pytest.mark.parametrize("rows", [[], "runs_remaining", 42, [row(), 7]])
def test_invalid_row_containers_are_refused(bundle, rows):
    with pytest.raises(ValueError):
        bundle.predict_proba(rows)


# --- missing, corrupt and incompatible bundles ------------------------------------------------------

def test_missing_bundle_directory_and_files(copy, tmp_path):
    with pytest.raises(BundleNotFound, match="directory not found"):
        load_bundle(tmp_path / "no-such-bundle")
    (copy / "model.joblib").unlink()
    with pytest.raises(BundleNotFound, match="no model.joblib"):
        load_bundle(copy)
    (copy / "metadata.json").unlink()
    with pytest.raises(BundleNotFound, match="no metadata.json"):
        load_bundle(copy)


def test_corrupted_model_is_refused_before_unpickling(copy, monkeypatch):
    data = bytearray((copy / "model.joblib").read_bytes())
    data[-10] ^= 0xFF
    (copy / "model.joblib").write_bytes(bytes(data))
    monkeypatch.setattr(joblib, "load", lambda *a, **k: pytest.fail("joblib.load must not be called"))
    with pytest.raises(BundleCorrupt, match="checksum .* does not match metadata"):
        load_bundle(copy)


@pytest.mark.parametrize("content, message", [
    ("{not json", "not valid JSON"), ("[1, 2]", "must contain a JSON object"),
    ('{"version": "x"}', "is missing bundle_format"),
])
def test_unreadable_metadata_is_corrupt(copy, content, message):
    (copy / "metadata.json").write_text(content)
    with pytest.raises(BundleCorrupt, match=message):
        load_bundle(copy)


@pytest.mark.parametrize("changes, error, message", [
    ({"feature_version": 1}, IncompatibleBundle, "feature_version 1"),
    ({"feature_columns": list(reversed(FEATURE_COLUMNS))}, IncompatibleBundle, "feature_columns"),
    ({"feature_columns": list(FEATURE_COLUMNS) + ["target"]}, IncompatibleBundle, "feature_columns"),
    ({"bundle_format": 2}, IncompatibleBundle, "bundle_format 2"),
    ({"algorithm": "random_forest"}, BundleCorrupt, "unknown algorithm"),
    ({"version": ""}, BundleCorrupt, "invalid version"),
    ({"model_sha256": "abc"}, BundleCorrupt, "invalid model_sha256"),
    ({"libraries": {"required": {}}}, BundleCorrupt, "libraries.required"),
    ({"libraries": "numpy"}, BundleCorrupt, "libraries.required"),
])
def test_incompatible_or_invalid_metadata_is_refused(copy, changes, error, message):
    edit_metadata(copy, **changes)
    with pytest.raises(error, match=message):
        load_bundle(copy)


def test_library_version_mismatch_and_missing_library_are_refused(copy):
    meta = json.loads((copy / "metadata.json").read_text())
    required = {**meta["libraries"]["required"], "numpy": "0.0.1", "not-a-real-package-xyz": "1.0"}
    edit_metadata(copy, libraries={**meta["libraries"], "required": required})
    with pytest.raises(IncompatibleBundle) as info:
        load_bundle(copy)
    assert "the bundle needs 0.0.1" in str(info.value) and "not-a-real-package-xyz 1.0 is not installed" in str(info.value)


def rehash(path):
    import hashlib
    edit_metadata(path, model_sha256="sha256:" + hashlib.sha256((path / "model.joblib").read_bytes()).hexdigest())


class FakeModel:
    """Checksum-valid but wrong model objects (pickled by these tests)."""

    def __init__(self, names, classes, value=0.5):
        self.feature_names_in_, self.classes_, self.value = names, classes, value

    def predict_proba(self, frame):
        import numpy as np
        return np.column_stack([1 - np.full(len(frame), self.value), np.full(len(frame), self.value)])


@pytest.mark.parametrize("obj, message", [
    ({"not": "a model"}, "not a fitted pipeline over FEATURE_COLUMNS"),
    (FakeModel(list(FEATURE_COLUMNS)[:-1], [0, 1]), "not a fitted pipeline over FEATURE_COLUMNS"),
    (FakeModel(list(FEATURE_COLUMNS), [1, 0]), r"classes must be \[0, 1\]"),
])
def test_checksum_valid_but_wrong_models_are_refused(copy, obj, message):
    joblib.dump(obj, copy / "model.joblib")
    rehash(copy)
    with pytest.raises(BundleCorrupt, match=message):
        load_bundle(copy)


def test_checksum_valid_file_that_cannot_be_unpickled(copy):
    (copy / "model.joblib").write_bytes(b"this is not a pickle")
    rehash(copy)
    with pytest.raises(BundleCorrupt, match="could not be loaded"):
        load_bundle(copy)


def test_out_of_range_model_output_is_refused(copy):
    joblib.dump(FakeModel(list(FEATURE_COLUMNS), [0, 1], value=1.5), copy / "model.joblib")
    rehash(copy)
    with pytest.raises(BundleCorrupt, match="outside"):
        load_bundle(copy).predict_proba(row())


# --- champion pointer ---------------------------------------------------------------------------------

@pytest.mark.parametrize("content, error, message", [
    (None, BundleNotFound, "no champion.json"),
    ("{bad", BundleCorrupt, "not a valid champion pointer"),
    ('{"previous": null}', BundleCorrupt, "not a valid champion pointer"),
    ('{"version": "../outside"}', BundleCorrupt, "invalid bundle version"),
    ('{"version": "missing-bundle"}', BundleNotFound, "directory not found"),
])
def test_invalid_champion_pointers(tmp_path, content, error, message):
    if content is not None:
        (tmp_path / "champion.json").write_text(content)
    with pytest.raises(error, match=message):
        load_champion(tmp_path)


def test_champion_pointer_must_match_the_bundle_metadata(tmp_path):
    shutil.copytree(MODELS / VERSION, tmp_path / "renamed")
    (tmp_path / "champion.json").write_text('{"version": "renamed"}')
    with pytest.raises(BundleCorrupt, match="metadata says"):
        load_champion(tmp_path)
