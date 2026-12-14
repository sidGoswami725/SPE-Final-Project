"""Candidate training: a configured training window (training and validation splits only), no evaluation-set
overlap or season reach, deterministic, atomic staging.

Runs on a small dataset built from the real fixtures in temporary directories. The last tests use the real M3
build (skipped where data/processed is absent): the champion's configuration reproduces the champion
(configuration, data provenance, predictions and 2023 metrics), and the 2008-2023 window selects exactly the
training and validation matches.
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
CONFIG_2023 = G.REPO_ROOT / "ml" / "configs" / "candidate-lr-2008-2023.yaml"
PROCESSED = G.REPO_ROOT / "data" / "processed" / "states-v2"
FIXTURE_2023 = {"1359480", "1359519", "9000002"}          # the 2023 fixture matches (9000002: undecided, unused)
FIXTURE_TEST = {"1426298", "1473453", "1473469", "1473481"}   # 2024-2025


def write_eval_manifest(path: Path, name: str, seasons: list[int], match_ids) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    files = {f"{m}.json": "sha256:-" for m in sorted(match_ids)}
    (path / "manifest.json").write_text(json.dumps({"eval_set": name, "seasons": seasons, "files": files}))
    return path


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    """A miniature repository root: states built from the fixtures and two frozen-set manifests, as in data/eval:
    eval (2023 fixtures, like validation-v1) and eval2 (2024-2025 fixtures, like validation-v2)."""
    root = tmp_path_factory.mktemp("repo")
    build(fixture_matches(), root / "states", SOURCE)
    write_eval_manifest(root / "eval", "fixture-v1", [2023], FIXTURE_2023)
    write_eval_manifest(root / "eval2", "fixture-v2", [2024, 2025], FIXTURE_TEST)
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
    assert (cfg["model"]["weighting"], cfg["seed"]) == (t["weighting"], t["seed"])
    assert list(cfg["training_seasons"]) == t["seasons"] == [2008, 2022]
    assert cfg["eval_set"] == "data/eval/validation-v1"


def test_the_2008_2023_config_changes_only_the_window_and_the_gate_set():
    default, new = yaml.safe_load(T.DEFAULT_CONFIG.read_text()), yaml.safe_load(CONFIG_2023.read_text())
    assert new["model"] == default["model"] and new["seed"] == default["seed"]          # nothing tuned
    assert (new["training_seasons"], new["eval_set"]) == ([2008, 2023], "data/eval/validation-v2")
    changed = {k for k in default.keys() | new.keys() if default.get(k) != new.get(k)}
    assert changed == {"name", "training_seasons", "eval_set"}
    cfg = T.load_config(CONFIG_2023)
    assert cfg["training_seasons"] == (2008, 2023)


def test_a_candidate_is_trained_and_staged(root, tmp_path):
    out = tmp_path / "staged"
    target = T.train_candidate(config(root), root=root, output_dir=out, now=NOW)
    bundle = load_bundle(target)
    meta = bundle.metadata
    assert target.parent == out and [p.name for p in out.iterdir()] == [target.name]     # no temporary leftovers
    assert bundle.version == target.name and bundle.version.startswith("20261211-lr-")
    assert meta["training"]["seasons"] == [2008, 2022] and meta["split"]["train_until"] == 2022
    assert meta["training"]["window"] == [2008, 2022] and meta["training"]["split"] == "train"
    assert meta["dataset"]["eval_set_overlap"] == 0 and meta["dataset"]["eval_set"] == "fixture-v1"
    assert meta["split"]["gate_eval_set"] == {"name": "fixture-v1", "seasons": [2023]}
    assert list(meta["dataset"]["split_files_sha256"]) == ["train.csv"]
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


def test_a_2023_window_adds_the_validation_season(root, tmp_path):
    """The between-season candidate: 2008-2023 rows (training and validation splits), gated on 2024-2025."""
    cfg = T.load_config(config(root, training_seasons=[2008, 2023], eval_set=str(root / "eval2")))
    rows, provenance = T.load_training(cfg, root)
    train_only, _ = T.load_training(T.load_config(config(root)), root)
    assert sorted(rows["season"].unique()) == sorted(set(train_only["season"]) | {2023})
    validation = G.M.load_split(root / "states", "validation")          # usable, decided 2023 fixtures only
    assert not validation.empty and set(validation["match_id"]) <= FIXTURE_2023
    assert set(rows["match_id"]) == set(train_only["match_id"]) | set(validation["match_id"])
    assert len(rows) == len(train_only) + len(validation)
    assert not set(rows["match_id"]) & FIXTURE_TEST and rows["season"].max() == 2023
    assert (provenance["seasons"], provenance["splits"]) == ([2008, 2023], ["train", "validation"])

    bundle = load_bundle(T.train_candidate(config(root, training_seasons=[2008, 2023], eval_set=str(root / "eval2")),
                                           root=root, output_dir=tmp_path / "staged", now=NOW))
    meta = bundle.metadata
    assert (meta["training"]["seasons"], meta["training"]["split"], meta["split"]["train_until"]) == \
        ([2008, 2023], "train+validation", 2023)
    assert meta["training"]["matches"] == rows["match_id"].nunique() and meta["training"]["states"] == len(rows)
    assert meta["base_rate"]["training_matches"] == rows["match_id"].nunique()      # 2023 counts in the base rate
    assert list(meta["dataset"]["split_files_sha256"]) == ["train.csv", "validation.csv"]
    G.check_no_leakage(bundle, (2024, 2025))           # the 2024-2025 gate set accepts it ...
    with pytest.raises(G.GateError, match="in-sample"):
        G.check_no_leakage(bundle, (2023,))            # ... and the 2023 set refuses it


def test_a_later_first_season_drops_earlier_rows(root):
    rows, provenance = T.load_training(T.load_config(config(root, training_seasons=[2010, 2022])), root)
    assert rows["season"].min() == 2010 and rows["season"].max() == 2022 and provenance["seasons"] == [2010, 2022]
    assert not {"335988", "335994", "336015"} & set(rows["match_id"])                # the 2008 fixtures


@pytest.mark.parametrize(("window", "message"), [
    ([2008, 2024], "never training data"),             # a test season
    ([2024, 2025], "never training data"),
    ([2008, 2026], "never training data"),             # the hold-out
    ([2007, 2022], "outside the frozen splits"),
    ([2023, 2008], "first season is after the last"),
    ([2008], r"\[first, last\]"),
    ("2008-2022", r"\[first, last\]"),
    ([2008, 2022.0], r"\[first, last\]"),
    ([2008, True], r"\[first, last\]"),
])
def test_invalid_windows_are_refused(root, window, message):
    with pytest.raises(T.TrainingError, match=message):
        T.load_config(config(root, training_seasons=window))


def test_the_old_training_split_key_is_refused(root):
    with pytest.raises(T.TrainingError, match="replaced by training_seasons"):
        T.load_config(config(root, training_split="train"))


def test_a_window_reaching_the_evaluation_seasons_is_refused(root, tmp_path):
    out = tmp_path / "staged"
    with pytest.raises(T.TrainingError, match="reach the seasons of the frozen evaluation set"):
        T.train_candidate(config(root, training_seasons=[2008, 2023]), root=root, output_dir=out, now=NOW)  # eval: 2023
    assert not out.exists() or not any(out.iterdir())


def test_a_window_season_without_data_is_refused(root):
    cfg = T.load_config(config(root, training_seasons=[2009, 2022]))          # no 2009 fixture
    with pytest.raises(T.TrainingError, match="first and last seasons must both be present"):
        T.load_training(cfg, root)


def test_an_evaluation_set_without_seasons_is_refused(root, tmp_path):
    bare = tmp_path / "eval"
    bare.mkdir()
    (bare / "manifest.json").write_text(json.dumps({"files": {"1359480.json": "x"}}))
    with pytest.raises(T.TrainingError, match="files and seasons"):
        T.load_training(T.load_config(config(root, eval_set=str(bare))), root)


def test_unsupported_models_are_refused(root):
    with pytest.raises(T.TrainingError, match="not supported"):
        T.load_config(config(root, model={"algorithm": "xgboost"}))


def test_overlap_with_the_evaluation_set_is_refused(root, tmp_path):
    leaky = write_eval_manifest(tmp_path / "eval", "leaky", [2023], {"335988"})   # a 2008 training match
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


@pytest.mark.skipif(not (PROCESSED / "train.csv").is_file(), reason="M3 build (data/processed) not present")
def test_the_2008_2023_window_on_the_real_build():
    """Exactly the 906 training and 71 validation matches: no 2024-2025 test or 2026 hold-out row, and none of
    the frozen validation-v2 matches."""
    cfg = T.load_config(CONFIG_2023)
    rows, provenance = T.load_training(cfg, G.REPO_ROOT)
    train, val = G.M.load_split(PROCESSED, "train"), G.M.load_split(PROCESSED, "validation")
    assert set(rows["match_id"]) == set(train["match_id"]) | set(val["match_id"])
    assert (rows["match_id"].nunique(), len(rows)) == (906 + 71, 105_437 + 8_428)
    assert sorted(rows["season"].unique()) == list(range(2008, 2024))
    v2 = json.loads((G.EVAL_SETS["validation-v2"].path / "manifest.json").read_text())
    assert not {Path(f).stem for f in v2["files"]} & set(rows["match_id"])
    assert (provenance["eval_set"], provenance["eval_set_seasons"]) == ("validation-v2", [2024, 2025])
