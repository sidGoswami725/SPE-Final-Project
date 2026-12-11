"""Candidate training: training split only, no evaluation-set overlap, deterministic, atomic staging.

Runs on a small dataset built from the real fixtures in temporary directories. The last test retrains the
champion's configuration on the real M3 build (skipped where data/processed is absent) and checks that it
reproduces the champion: configuration, data provenance, predictions and 2023 metrics.
"""

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest
import yaml

import quality_gate as G
import train_candidate as T
from build_datasets import build
from ipl_core.model import load_bundle
from test_build_datasets import SOURCE, fixture_matches

NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    """A miniature repository root: states built from the fixtures and a frozen-set manifest of 2023 fixtures."""
    root = tmp_path_factory.mktemp("repo")
    build(fixture_matches(), root / "states", SOURCE)
    eval_dir = root / "eval"
    eval_dir.mkdir()
    (eval_dir / "manifest.json").write_text(json.dumps({"files": {"1359480.json": "x", "1359519.json": "y"}}))
    return root


def config(root: Path, **changes) -> Path:
    cfg = yaml.safe_load(T.DEFAULT_CONFIG.read_text())
    cfg.update(data_dir=str(root / "states"), eval_set=str(root / "eval"), output_dir=str(root / "out"))
    model = changes.pop("model", {})
    cfg.update(changes)
    cfg["model"].update(model)
    path = root / f"config-{len(list(root.glob('config-*')))}.yaml"
    path.write_text(yaml.safe_dump(cfg))
    return path


def test_the_default_config_is_the_champions_configuration():
    cfg = T.load_config(T.DEFAULT_CONFIG)
    champion = json.loads((G.REPO_ROOT / "models" / "20261205-lr-3c091d5c8cc8" / "metadata.json").read_text())
    t = champion["training"]
    assert {"scaler": cfg["model"]["scaler"], "C": cfg["model"]["C"]} == t["params"]
    assert (cfg["model"]["weighting"], cfg["seed"], cfg["training_split"]) == (t["weighting"], t["seed"], "train")


def test_a_candidate_is_trained_and_staged(root, tmp_path):
    out = tmp_path / "staged"
    target = T.train_candidate(config(root), root=root, output_dir=out, now=NOW)
    bundle = load_bundle(target)
    meta = bundle.metadata
    assert target.parent == out and [p.name for p in out.iterdir()] == [target.name]     # no temporary leftovers
    assert bundle.version == target.name and bundle.version.startswith("20261211-lr-")
    assert meta["training"]["seasons"][1] <= 2022 and meta["split"]["train_until"] == 2022
    assert meta["training"]["split"] == "train" and meta["dataset"]["eval_set_overlap"] == 0
    assert meta["reproducibility"]["refit_predictions_identical"] is True
    assert set(meta["reproducibility"]) >= {"training_commit", "code_dirty"}
    assert meta["evidence"]["independent_test"] is None
    assert 0 < meta["base_rate"]["p"] < 1
    G.check_no_leakage(bundle)                         # the gate accepts its training seasons


def test_training_is_deterministic(root, tmp_path):
    a = load_bundle(T.train_candidate(config(root), root=root, output_dir=tmp_path / "a", now=NOW))
    b = load_bundle(T.train_candidate(config(root), root=root, output_dir=tmp_path / "b", now=NOW))
    rows = G.load_eval_set().rows.head(500)
    assert np.array_equal(G.predict(a, rows), G.predict(b, rows))


@pytest.mark.parametrize("split", ["validation", "test", "holdout"])
def test_only_the_training_split_is_accepted(root, split):
    with pytest.raises(T.TrainingError, match="never training data"):
        T.load_config(config(root, training_split=split))


def test_unsupported_models_are_refused(root):
    with pytest.raises(T.TrainingError, match="not supported"):
        T.load_config(config(root, model={"algorithm": "xgboost"}))


def test_overlap_with_the_evaluation_set_is_refused(root, tmp_path):
    leaky = tmp_path / "eval"
    leaky.mkdir()
    (leaky / "manifest.json").write_text(json.dumps({"files": {"335988.json": "x"}}))   # a 2008 training match
    out = tmp_path / "staged"
    with pytest.raises(T.TrainingError, match="frozen evaluation set are in the training rows"):
        T.train_candidate(config(root, eval_set=str(leaky)), root=root, output_dir=out, now=NOW)
    assert not out.exists() or not any(out.iterdir())


def test_non_deterministic_training_stages_nothing(root, tmp_path, monkeypatch):
    real_fit, calls = T.fit, []

    def unstable(cfg, train):
        calls.append(1)
        pipe = real_fit(cfg, train)
        if len(calls) == 2:
            pipe.named_steps["model"].coef_ *= 1.01
        return pipe
    monkeypatch.setattr(T, "fit", unstable)
    out = tmp_path / "staged"
    with pytest.raises(T.TrainingError, match="not deterministic"):
        T.train_candidate(config(root), root=root, output_dir=out, now=NOW)
    assert not out.exists() or not any(out.iterdir())


def test_a_failure_while_staging_leaves_no_bundle(root, tmp_path, monkeypatch):
    def broken(path):
        raise RuntimeError("load_bundle failed")
    monkeypatch.setattr(T, "load_bundle", broken)
    out = tmp_path / "staged"
    with pytest.raises(RuntimeError):
        T.train_candidate(config(root), root=root, output_dir=out, now=NOW)
    assert list(out.iterdir()) == []


def test_a_staged_bundle_is_never_overwritten(root, tmp_path):
    out = tmp_path / "staged"
    T.train_candidate(config(root), root=root, output_dir=out, now=NOW)
    before = {p: p.read_bytes() for p in out.rglob("*") if p.is_file()}
    with pytest.raises(T.TrainingError, match="never overwritten"):
        T.train_candidate(config(root), root=root, output_dir=out, now=NOW)
    assert {p: p.read_bytes() for p in out.rglob("*") if p.is_file()} == before


@pytest.mark.skipif(not (G.REPO_ROOT / "data" / "processed" / "states-v2" / "train.csv").is_file(),
                    reason="M3 build (data/processed) not present")
def test_the_champions_configuration_reproduces_the_champion(tmp_path):
    target = T.train_candidate(T.DEFAULT_CONFIG, output_dir=tmp_path, now=NOW)
    result = T.compare_with(target, G.REPO_ROOT / "models" / "20261205-lr-3c091d5c8cc8", G.load_eval_set())
    assert result["reproduces"], json.dumps(result["checks"], indent=2)
    assert result["checks"]["predictions"]["max_abs_difference"] <= G.EQUIVALENCE_TOLERANCE
