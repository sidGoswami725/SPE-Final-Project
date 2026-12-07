"""M8.2 one-time hold-out evaluation (ml/evaluate_holdout.py).

Most tests run on the small dataset built from the real fixtures, whose single hold-out match is a fixture
copied into 2026 (no real 2026 data is needed or read), with the champion bundle from models/. The tracked
report and record paths are redirected to temporary directories. The last test needs the real snapshot and
the recorded evaluation and is skipped elsewhere.
"""

import json
import shutil
from pathlib import Path

import numpy as np
import pytest
import yaml

pytest.importorskip("sklearn")

import evaluate_holdout as H  # noqa: E402
import modeling as M  # noqa: E402
from build_datasets import build  # noqa: E402
from ipl_core.model import load_champion  # noqa: E402
from ipl_core.parse import parse_match  # noqa: E402
from test_build_datasets import SOURCE, fixture_matches  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
HOLDOUT_ID = "9000001"           # the fixture copy dated 2026 in test_build_datasets.fixture_matches


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory):
    out = tmp_path_factory.mktemp("states-v2")
    build(fixture_matches(), out, SOURCE)
    return out


@pytest.fixture(scope="module")
def season():
    return {mid: m for mid, m in ((mid, parse_match(d, mid)) for mid, d in fixture_matches()) if m.season == 2026}


@pytest.fixture(scope="module")
def bundle():
    return load_champion(REPO_ROOT / "models")


@pytest.fixture(scope="module")
def cfg():
    return yaml.safe_load(H.CONFIG_PATH.read_text())


@pytest.fixture
def redirected(tmp_path, monkeypatch):
    """Tracked outputs go to tmp_path; nothing under ml/reports is touched."""
    paths = {"RECORD_PATH": tmp_path / "m8-holdout-results.json", "REPORT_PATH": tmp_path / "m8-holdout-report.md",
             "FIGURE_PATH": tmp_path / "figures" / "holdout-calibration.png", "OUTPUT_DIR": tmp_path / "outputs"}
    for name, value in paths.items():
        monkeypatch.setattr(H, name, value)
    return paths


# --- the hold-out stays out of training, selection and test code -------------------------------------

def test_training_code_still_refuses_the_holdout(data_dir):
    with pytest.raises(ValueError, match="not used in M4"):
        M.load_split(data_dir, "holdout")
    rows = M._read_split(data_dir, "holdout")
    assert set(rows["split"]) == {"holdout"} and set(rows["match_id"]) == {HOLDOUT_ID}
    assert (rows["is_terminal"] == 0).all()


def test_only_the_evaluation_script_reads_the_holdout():
    ml = REPO_ROOT / "ml"
    readers = sorted(p.name for p in ml.glob("*.py") if "_read_split" in p.read_text() and p.name != "modeling.py")
    # M8.2's one-time evaluation, and the M8.2.1 research-only adaptation experiment (contract revision 9 proposal),
    # whose candidates are never packaged or selected
    assert readers == ["adaptive_experiment.py", "evaluate_holdout.py"]
    for script in ("train_models.py", "evaluate_test.py", "package_bundle.py"):
        assert "evaluate_holdout" not in (ml / script).read_text()
        assert "adaptive_experiment" not in (ml / script).read_text()


# --- guards ------------------------------------------------------------------------------------------

def test_a_second_evaluation_is_refused_before_any_data_is_read(redirected, monkeypatch):
    redirected["RECORD_PATH"].write_text("{}")
    monkeypatch.setattr(H, "run", lambda **_: pytest.fail("data must not be read"))
    with pytest.raises(SystemExit, match="already been evaluated once"):
        H.main([])


def test_reproduce_needs_a_record(redirected):
    with pytest.raises(SystemExit, match="nothing to reproduce"):
        H.main(["--reproduce"])


def test_the_recorded_evaluation_is_the_guard_and_is_tracked():
    assert H.RECORD_PATH.parent == REPO_ROOT / "ml" / "reports"          # tracked, unlike ml/outputs/
    ignored = (REPO_ROOT / ".gitignore").read_text()
    assert "ml/outputs/" in ignored and "ml/reports" not in ignored


# --- integrity checks --------------------------------------------------------------------------------

def test_eligibility_must_equal_the_agreed_counts(season, data_dir):
    rows = H.read_csv_rows(data_dir / "matches.csv")
    got = H.check_eligibility(season, rows, expected_matches=1, expected_usable=1, expected_excluded={})
    assert got["usable_ids"] == [HOLDOUT_ID] and got["excluded"] == []
    with pytest.raises(H.HoldoutCheckError, match="74"):
        H.check_eligibility(season, rows)                       # the real expectation: 74 / 70 / four exclusions
    tampered = [dict(r, status="excluded", excluded_reasons="tie") if r["match_id"] == HOLDOUT_ID else r for r in rows]
    with pytest.raises(H.HoldoutCheckError, match="M3 build says excluded"):
        H.check_eligibility(season, tampered, expected_matches=1, expected_usable=1, expected_excluded={})


def test_states_must_equal_ipl_core(season, data_dir):
    df = M._read_split(data_dir, "holdout")
    terminal = H.read_csv_rows(data_dir / "terminal.csv")
    usable = list(season.values())
    assert H.check_states(usable, df, terminal)["states"] == len(df)
    changed = df.copy()
    changed.loc[changed.index[3], "runs_remaining"] += 1
    with pytest.raises(H.HoldoutCheckError, match="runs_remaining"):
        H.check_states(usable, changed, terminal)
    with pytest.raises(H.HoldoutCheckError, match="terminal"):
        H.check_states(usable, df, [dict(r, outcome="chase_lost", label="0") for r in terminal])


def test_the_champion_must_be_the_model_evaluated_on_test(tmp_path):
    models = tmp_path / "models"
    shutil.copytree(REPO_ROOT / "models", models)
    _, info = H.check_champion(models)
    assert info["training_seasons"] == [2008, 2022] and info["tested_on"] == [2024, 2025]
    meta_path = models / info["version"] / "metadata.json"
    meta = json.loads(meta_path.read_text())
    meta["historical_m4_results"]["test_evaluated_model_sha256"] = "sha256:" + "0" * 64
    meta_path.write_text(json.dumps(meta))
    with pytest.raises(H.HoldoutCheckError, match="not the model evaluated"):
        H.check_champion(models)


# --- evaluation --------------------------------------------------------------------------------------

def test_evaluation_uses_the_runtime_path_and_the_m4_metrics(data_dir, bundle, cfg):
    df = M._read_split(data_dir, "holdout")
    results, predictions = H.evaluate(df, bundle, cfg, {"nowhere"}, 0.55)
    a = bundle.algorithm
    np.testing.assert_array_equal(predictions["p_champion"], M.predict(bundle.pipeline, df))
    assert results["metrics"][a] == M.metrics(df, predictions["p_champion"], 10)
    assert results["metrics"]["base_rate"]["match_weighted"]["brier"] == pytest.approx(
        float(np.mean((0.55 - df["label"]) ** 2)))
    assert results["metrics"][a]["n_matches"] == 1 and results["metrics"][a]["n_states"] == len(df)
    [match] = results["per_match"]
    assert match["match_id"] == HOLDOUT_ID and match["states"] == len(df)
    assert results["venues"][a]["groups"].keys() == {"unseen venues"}


def test_bootstrap_helpers():
    values = np.array([0.2, 0.4, 0.6])
    b = H.bootstrap_mean(values, 500, 1)
    assert b["mean"] == pytest.approx(0.4) and b["ci95"][0] <= 0.4 <= b["ci95"][1]
    assert b == H.bootstrap_mean(values, 500, 1)                       # seeded: reproducible
    d = H.bootstrap_difference(values + 1, values, 500, 1)
    assert d["difference"] == pytest.approx(1.0)


def test_full_run_on_synthetic_data_writes_report_and_record_once(redirected, monkeypatch, season, data_dir, cfg):
    """End to end through main() on the fixture hold-out: snapshot, dataset and M4 test-record checks are
    replaced (they need the real data); everything else is the real code."""
    rows = H.read_csv_rows(data_dir / "matches.csv")
    monkeypatch.setattr(H, "EXPECTED_MATCHES", 1)
    monkeypatch.setattr(H, "EXPECTED_USABLE", 1)
    monkeypatch.setattr(H, "EXPECTED_EXCLUDED", {})
    monkeypatch.setattr(H, "DATA_DIR", data_dir)
    monkeypatch.setattr(H, "verify_snapshot", lambda: (season, {
        "archive": "fixtures", "archive_sha256": "sha256:" + "a" * 64, "contents_sha256": "sha256:" + "b" * 64,
        "json_files": len(rows), "extracted_dir": "fixtures", "extracted_2026_files_identical": 1}))
    monkeypatch.setattr(H, "check_dataset", lambda data_dir, bundle: {
        "dir": "tmp", "manifest_sha256": "sha256:" + "c" * 64, "holdout_csv_sha256": "sha256:" + "d" * 64,
        "holdout_rows": 1})

    def fake_reference(m4_dir, bundle, cfg):                 # the same synthetic rows stand in for the test set
        df = M._read_split(data_dir, "holdout")
        p = M.predict(bundle.pipeline, df)
        return {"record": "test", "record_sha256": "sha256:" + "e" * 64, "seasons": [2024, 2025],
                "metrics": {bundle.algorithm: M.metrics(df, p), "base_rate": M.metrics(df, np.full(len(df), 0.55))},
                "vs_base_rate": {}, "per_match": M.per_match_frame(df, p), "first_state_accuracy": 1.0,
                "first_state_matches": 1}
    monkeypatch.setattr(H, "test_reference", fake_reference)

    assert H.main([]) == 0
    record = json.loads(redirected["RECORD_PATH"].read_text())
    assert record["counts"]["matches_evaluated"] == 1 and record["evaluated_at"]
    assert record["comparison"]["test_2024_2025"]["difference_holdout_minus_test"]["log_loss"]["difference"] == 0
    report = redirected["REPORT_PATH"].read_text()
    for heading in ("## Dataset integrity", "## Matches and states", "## Methodology", "## Results (2026)",
                    "## Comparison with the 2024–2025 test evaluation", "## Calibration",
                    "## Limitations and interpretation"):
        assert heading in report
    assert redirected["FIGURE_PATH"].is_file() and (redirected["OUTPUT_DIR"] / "holdout_predictions.csv").is_file()
    assert H.main(["--reproduce"]) == 0                       # identical apart from the timestamp
    report_bytes = redirected["REPORT_PATH"].read_bytes()
    monkeypatch.setattr(H, "run", lambda **_: pytest.fail("--write-report must not evaluate"))
    assert H.main(["--write-report"]) == 0                    # re-rendered from the record alone
    assert redirected["REPORT_PATH"].read_bytes() == report_bytes
    with pytest.raises(SystemExit, match="already been evaluated once"):
        H.main([])


# --- the recorded evaluation (training machine only) -------------------------------------------------

@pytest.mark.snapshot
@pytest.mark.skipif(not (H.RECORD_PATH.is_file() and (H.M4_DIR / "test_results.json").is_file()
                         and (REPO_ROOT / "data" / "raw" / "ipl_json-20261202.zip").is_file()
                         and (H.DATA_DIR / "holdout.csv").is_file()),
                    reason="needs the recorded evaluation, the snapshot, the M3 build and the M4 outputs")
def test_the_recorded_evaluation_reproduces_and_writes_nothing():
    tracked = [H.RECORD_PATH, H.REPORT_PATH, H.FIGURE_PATH]
    before = {p: p.read_bytes() for p in tracked}
    assert H.main(["--reproduce"]) == 0
    assert {p: p.read_bytes() for p in tracked} == before
    record = json.loads(H.RECORD_PATH.read_text())
    assert (record["counts"]["matches_in_season"], record["counts"]["matches_evaluated"],
            record["counts"]["states_evaluated"]) == (74, 70, 8081)
