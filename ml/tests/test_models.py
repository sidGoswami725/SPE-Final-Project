"""M4 modelling: feature matrix, data guards, weights, shared features, and the train -> freeze -> test cycle.

Runs on a small dataset built from the real fixtures (no snapshot needed), in temporary directories, with
the tracked report paths redirected.
"""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

import evaluate_test
import modeling as M
import train_models
from build_datasets import build
from ipl_core import FEATURE_COLUMNS
from ipl_core.parse import parse_match
from ipl_core.states import match_states
from test_build_datasets import SOURCE, fixture_matches


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory):
    out = tmp_path_factory.mktemp("states-v2")
    build(fixture_matches(), out, SOURCE)
    return out


@pytest.fixture(scope="module")
def train(data_dir):
    return M.load_split(data_dir, "train")


def fitted_lr(train):
    return M.fit(M.logistic_regression(0.01, "standard", 1, 100, 1000), train, np.ones(len(train)))


# --- data guards and feature matrix -----------------------------------------------------------------

def test_feature_matrix_is_exactly_the_nine_contract_features(train):
    X = M.feature_frame(train)
    assert tuple(X.columns) == FEATURE_COLUMNS
    for metadata in ("target", "match_id", "state_index", "delivery_seq", "label", "outcome", "runs", "date"):
        assert metadata not in X.columns
    pipe = fitted_lr(train)
    assert tuple(pipe.feature_names_in_) == FEATURE_COLUMNS


def test_holdout_and_unknown_splits_are_refused(data_dir):
    for split in ("holdout", "terminal", "matches"):
        with pytest.raises(ValueError, match="not used in M4"):
            M.load_split(data_dir, split)


def test_tampered_or_terminal_rows_are_refused(data_dir, tmp_path):
    for f in data_dir.iterdir():
        (tmp_path / f.name).write_bytes(f.read_bytes())
    path = tmp_path / "train.csv"
    path.write_text(path.read_text() + "\n")
    with pytest.raises(ValueError, match="manifest checksum"):
        M.load_split(tmp_path, "train")
    # a terminal row with a matching checksum is still refused
    terminal = pd.read_csv(tmp_path / "terminal.csv", dtype=str, keep_default_na=False)
    rows = pd.read_csv(data_dir / "train.csv", dtype=str, keep_default_na=False)
    pd.concat([rows, terminal[terminal["split"] == "train"].head(1)]).to_csv(path, index=False)
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    manifest["files"]["train.csv"]["sha256"] = M.sha256_file(path)
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="terminal states"):
        M.load_split(tmp_path, "train")


def test_dataset_for_another_feature_version_is_refused(data_dir, tmp_path):
    for f in data_dir.iterdir():
        (tmp_path / f.name).write_bytes(f.read_bytes())
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    manifest["feature_version"] = 1
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="feature version"):
        M.load_split(tmp_path, "train")


def test_match_balanced_weights_give_every_match_the_same_total(train):
    w = M.training_weights(train, M.MATCH_BALANCED)
    totals = pd.Series(w).groupby(train["match_id"].to_numpy()).sum()
    assert np.allclose(totals, totals.iloc[0]) and w.mean() == pytest.approx(1.0)
    assert (M.training_weights(train, M.STATE) == 1).all()
    with pytest.raises(ValueError):
        M.training_weights(train, "other")


def test_base_rate_counts_each_training_match_once(train):
    p, wins, matches = M.base_rate_from_training(train)
    labels = train.groupby("match_id")["label"].first()
    assert (wins, matches) == (int(labels.sum()), len(labels)) and p == wins / matches


def test_csv_rows_and_ipl_core_states_give_identical_predictions(train):
    """Training reads the CSV; inference will use MatchState.features(): both must feed the same input."""
    pipe = fitted_lr(train)
    data = json.loads((Path(__file__).resolve().parents[2] / "data/fixtures/cricsheet/1082591.json").read_text())
    states = [s for s in match_states(parse_match(data, "1082591")) if not s.is_terminal]
    from_states = pipe.predict_proba(pd.DataFrame([s.features() for s in states]))[:, 1]
    rows = train[train["match_id"] == "1082591"]
    assert np.array_equal(M.predict(pipe, rows), from_states)


def test_unseen_categories_are_ignored_not_errors(train):
    row = M.feature_frame(train).head(1).assign(venue="A ground never seen", batting_team="New Franchise")
    p = fitted_lr(train).predict_proba(row)[:, 1]
    assert 0 < p[0] < 1


def test_xgboost_pipeline_uses_the_same_input(train):
    pipe = M.fit(M.xgboost({"n_estimators": 5, "max_depth": 2, "n_jobs": 1}, 1), train, np.ones(len(train)))
    assert tuple(pipe.feature_names_in_) == FEATURE_COLUMNS
    assert pipe.named_steps["preprocess"].named_transformers_["categorical"].handle_unknown == "ignore"


def test_bootstrap_and_groups(train):
    pipe = fitted_lr(train)
    probs = M.predict(pipe, train)
    a = M.per_match_frame(train, probs)
    b = M.per_match_frame(train, np.full(len(train), 0.5))
    r1 = M.paired_bootstrap(a, b, "log_loss", 200, 7)
    assert r1 == M.paired_bootstrap(a, b, "log_loss", 200, 7)          # seeded: reproducible
    assert r1["difference"] < 0 and r1["ci95"][0] <= r1["difference"] <= r1["ci95"][1]
    with pytest.raises(ValueError):
        M.paired_bootstrap(a, b.iloc[1:], "log_loss", 10, 1)
    cfg = yaml.safe_load((train_models.DEFAULT_CONFIG).read_text())["evaluation"]
    groups = M.group_metrics(train, probs, cfg)
    for family, rows in groups.items():
        assert sum(r["n_states"] for r in rows) == len(train), family
    with pytest.raises(AssertionError, match="do not cover"):
        M.group_metrics(train, probs, {**cfg, "stage": [["early", 0, 10]]})
    venues = M.venue_metrics(train, probs, set(train["venue"]) - {train["venue"].iloc[0]})
    assert venues["unseen_venues"][0]["venue"] == train["venue"].iloc[0]
    assert set(venues["groups"]) == {"unseen venues", "seen venues"}


# --- the full cycle: search, select, freeze, evaluate test once --------------------------------------

@pytest.fixture
def experiment(data_dir, tmp_path, monkeypatch):
    cfg = yaml.safe_load(train_models.DEFAULT_CONFIG.read_text())
    cfg.update({"experiment": "m4-test", "data_dir": str(data_dir), "output_dir": str(tmp_path / "out")})
    cfg["logistic_regression"].update({"C": [0.01, 1.0], "scaler": ["standard"], "quantiles": 100})
    cfg["xgboost"].update({"max_depth": [2], "learning_rate": [0.1], "min_child_weight": [5], "n_estimators": [5, 10],
                           "n_jobs": 1})
    cfg["evaluation"]["bootstrap_resamples"] = 50
    config = tmp_path / "m4-test.yaml"
    config.write_text(yaml.safe_dump(cfg))
    monkeypatch.setattr(train_models, "REPORT_PATH", tmp_path / "model-report.md")
    monkeypatch.setattr(train_models, "FIGURES", tmp_path / "figures")
    monkeypatch.setattr(evaluate_test, "REPORT_PATH", tmp_path / "test-report.md")
    return config, tmp_path / "out"


def test_train_select_freeze_then_evaluate_test_once(experiment, tmp_path):
    config, out = experiment
    selection = train_models.run(config)
    results = pd.read_csv(out / "search_results.csv")
    assert len(results) == 2 * (2 + 2)                      # 2 weightings x (2 LR + 1 XGB fit x 2 tree counts)
    best = results.sort_values(["val_mw_log_loss", "val_mw_brier", "order"]).iloc[0]
    assert selection["selected"]["config_id"] == best["config_id"]
    assert selection["feature_columns"] == list(FEATURE_COLUMNS) and selection["frozen"] is True
    assert "test.csv" in selection["data"]["files"] and "holdout.csv" not in selection["data"]["files"]
    for name in ("selection.json", "validation_results.json", "validation_predictions.csv", "train.log"):
        assert (out / name).is_file()
    assert (tmp_path / "figures" / "validation-calibration.png").is_file()
    report = (tmp_path / "model-report.md").read_text()
    assert "## Selected model (frozen)" in report and "Test and the 2026 hold-out were not read." in report

    assert evaluate_test.main(["--config", str(config)]) == 0
    test_results = json.loads((out / "test_results.json").read_text())
    assert test_results["selected"]["config_id"] == selection["selected"]["config_id"]
    assert set(test_results["metrics"]) == {selection["selected"]["algorithm"], "base_rate"}
    assert (tmp_path / "test-report.md").read_text().startswith("# M4 final test report")

    with pytest.raises(SystemExit, match="already been evaluated once"):
        evaluate_test.main(["--config", str(config)])
    assert evaluate_test.main(["--config", str(config), "--reproduce"]) == 0
    with pytest.raises(SystemExit, match="Re-tuning after test evaluation is not allowed"):
        train_models.run(config)


def test_test_evaluation_refuses_changed_inputs(experiment):
    config, out = experiment
    with pytest.raises(SystemExit, match="run ml/train_models.py first"):
        evaluate_test.main(["--config", str(config)])
    selection = train_models.run(config)
    with pytest.raises(SystemExit, match="nothing to reproduce"):
        evaluate_test.main(["--config", str(config), "--reproduce"])
    model = Path(selection["selected"]["model"]["path"])
    original = model.read_bytes()
    model.write_bytes(original + b"x")
    with pytest.raises(SystemExit, match="not the frozen model"):
        evaluate_test.main(["--config", str(config)])
    model.write_bytes(original)
    config.write_text(config.read_text() + "\n# edited after selection\n")
    with pytest.raises(SystemExit, match="changed after selection"):
        evaluate_test.main(["--config", str(config)])
    assert not (out / "test_results.json").exists()
