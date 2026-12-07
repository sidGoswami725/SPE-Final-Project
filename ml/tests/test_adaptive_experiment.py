"""M8.2.1 chronological adaptation experiment (ml/adaptive_experiment.py): temporal leakage, match-level
separation, strategy logic, the gate rule, and the frozen design.

The experiment runs on a small dataset built from the real fixtures plus ten fixture copies dated in 2026, spread
over five synthetic blocks. Its champion is the champion configuration fitted on that dataset's training split,
packaged in a temporary models/ directory, so the "re-fit reproduces the champion" control runs here too. No real
2026 data is read, and nothing under models/ or ml/reports/ is written. The last test needs the recorded run.
"""

import copy
import hashlib
import json
import shutil
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest
import yaml

pytest.importorskip("sklearn")

import adaptive_experiment as X  # noqa: E402
import modeling as M  # noqa: E402
from build_datasets import build  # noqa: E402
from ipl_core import FEATURE_COLUMNS  # noqa: E402
from ipl_core.features import NUMERIC_FEATURES  # noqa: E402
from ipl_core.parse import parse_match  # noqa: E402
from test_build_datasets import SOURCE, fixture_matches  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_CONFIG = REPO_ROOT / "ml" / "configs" / "m8-adaptive.yaml"
# two synthetic 2026 matches per block, on these dates (the 4th block has a double-header)
SYNTHETIC_DATES = ["2026-04-01", "2026-04-02", "2026-04-05", "2026-04-06", "2026-04-09", "2026-04-10",
                   "2026-04-13", "2026-04-13", "2026-04-17", "2026-04-18"]


def synthetic_matches():
    base = [(mid, d) for mid, d in fixture_matches() if mid != "9000001"]
    usable = [(mid, d) for mid, d in base if parse_match(d, mid).excluded_reason is None]
    extra = []
    for i, day in enumerate(SYNTHETIC_DATES):
        src = copy.deepcopy(usable[i % len(usable)][1])
        src["info"]["dates"], src["info"]["season"] = [day], "2026"
        extra.append((str(9100001 + i), src))
    return base + extra


def synthetic_config(tmp: Path) -> dict:
    cfg = yaml.safe_load(REAL_CONFIG.read_text())
    cfg["blocks"] = [
        {"name": "W0", "first": "2026-04-01", "last": "2026-04-03", "role": "warm_up"},
        {"name": "W1", "first": "2026-04-04", "last": "2026-04-07", "role": "gate"},
        {"name": "W2", "first": "2026-04-08", "last": "2026-04-11", "role": "gate"},
        {"name": "W3", "first": "2026-04-12", "last": "2026-04-15", "role": "gate"},
        {"name": "W4", "first": "2026-04-16", "last": "2026-04-20", "role": "gate_report_only"},
    ]
    cfg["expected_matches"] = {"W0": 2, "W1": 2, "W2": 2, "W3": 2, "W4": 2}
    cfg["gate"]["min_matches"] = 2
    cfg["gate"]["bootstrap_resamples"] = cfg["evaluation"]["bootstrap_resamples"] = 200
    cfg["output_dir"] = str(tmp / "outputs")
    path = tmp / "config.yaml"
    path.write_text(yaml.safe_dump(cfg, sort_keys=False))
    return X.load_config(path)


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("adaptive")
    data_dir = tmp / "states-v2"
    build(synthetic_matches(), data_dir, SOURCE)
    cfg = synthetic_config(tmp)
    # a champion with the champion's configuration, fitted on this dataset's training split
    train = M.load_split(data_dir, "train")
    pipe = X.fit_candidate(cfg, train, train.iloc[0:0])
    models = tmp / "models"
    shutil.copytree(REPO_ROOT / "models", models)
    bundle_dir = models / cfg["champion"]
    joblib.dump(pipe, bundle_dir / "model.joblib")
    sha = "sha256:" + hashlib.sha256((bundle_dir / "model.joblib").read_bytes()).hexdigest()
    meta = json.loads((bundle_dir / "metadata.json").read_text())
    meta["model_sha256"] = meta["historical_m4_results"]["test_evaluated_model_sha256"] = sha
    (bundle_dir / "metadata.json").write_text(json.dumps(meta))
    record, artifacts = X.run_experiment(cfg, data_dir, models, verify_inputs=False)
    return {"tmp": tmp, "data_dir": data_dir, "cfg": cfg, "models": models, "train": train,
            "record": json.loads(json.dumps(record, default=float)), "artifacts": artifacts}


# --- the frozen design -------------------------------------------------------------------------------

def test_the_config_is_exactly_the_approved_design():
    cfg = X.load_config(REAL_CONFIG)
    assert [(b["name"], b["first"], b["last"], b["role"]) for b in cfg["blocks"]] == [
        ("W0", "2026-03-28", "2026-04-10", "warm_up"), ("W1", "2026-04-11", "2026-04-20", "gate"),
        ("W2", "2026-04-21", "2026-05-03", "gate"), ("W3", "2026-05-04", "2026-05-16", "gate"),
        ("W4", "2026-05-17", "2026-05-31", "gate_report_only")]
    assert cfg["expected_matches"] == {"W0": 14, "W1": 14, "W2": 15, "W3": 13, "W4": 14}
    assert cfg["gate"] == {"min_matches": 12, "bootstrap_resamples": 2000,
                           "log_loss": {"max_mean_difference": -0.005, "ci95_upper_below": 0.0},
                           "brier": {"ci95_upper_at_most": 0.002}, "ece_state_weighted": {"max_increase": 0.02},
                           "accuracy": "report_only"}
    assert cfg["candidates"]["training_splits"] == ["train"]
    assert cfg["candidates"]["model"] == {"algorithm": "logistic_regression", "scaler": "standard", "C": 0.001,
                                          "weighting": "state", "quantiles": 1000, "max_iter": 10000}
    assert (cfg["seed"], cfg["availability"], cfg["champion"]) == (20261205, "next_date", "20261205-lr-3c091d5c8cc8")
    assert cfg["evaluation"]["calibration_bins"] == 10 and cfg["evaluation"]["pooled_blocks"] == ["W1", "W2", "W3", "W4"]


def test_bad_schedules_are_refused(tmp_path):
    cfg = yaml.safe_load(REAL_CONFIG.read_text())
    cfg["blocks"][2]["first"] = "2026-04-15"                         # overlaps W1
    (tmp_path / "c.yaml").write_text(yaml.safe_dump(cfg))
    with pytest.raises(X.ExperimentError, match="overlap"):
        X.load_config(tmp_path / "c.yaml")


# --- schedule and temporal separation ----------------------------------------------------------------

def test_blocks_partition_matches_by_whole_dates(world):
    rec = world["record"]
    ids = [m for b in rec["schedule"] for m in b["match_ids"]]
    assert len(ids) == len(set(ids)) == 10
    hold = world["artifacts"]["hold"]
    for b in rec["schedule"]:
        dates = set(hold.loc[hold["match_id"].isin(b["match_ids"]), "date"])
        assert all(b["first"] <= d <= b["last"] for d in dates)
    same_day = hold[hold["date"] == "2026-04-13"]["match_id"].unique()   # the double-header
    assert len(same_day) == 2 and len({X.assign_blocks(hold.groupby("match_id")["date"].first(),
                                                         world["cfg"])[m] for m in same_day}) == 1


def test_wrong_block_counts_stop_the_run(world):
    cfg = copy.deepcopy(world["cfg"])
    cfg["expected_matches"]["W2"] = 3
    hold = world["artifacts"]["hold"]
    with pytest.raises(X.ExperimentError, match="pre-registered"):
        X.assign_blocks(hold.groupby("match_id")["date"].first(), cfg)


def test_candidates_train_only_on_matches_dated_before_their_block(world):
    rec, hold = world["record"], world["artifacts"]["hold"]
    first = {b["name"]: b["first"] for b in rec["schedule"]}
    names = [b["name"] for b in rec["schedule"]]
    for c in rec["candidates"]:
        used = set(c["training_2026_match_ids"])
        dates = set(hold.loc[hold["match_id"].isin(used), "date"])
        assert all(d < c["trained_before"] == first[c["gate_block"]] for d in dates)
        later = {m for b in rec["schedule"][names.index(c["gate_block"]):] for m in b["match_ids"]}
        assert not used & later                                         # never evaluated on a training match
        assert used == {m for b in rec["schedule"][:names.index(c["gate_block"])] for m in b["match_ids"]}
    assert [c["training_2026_matches"] for c in rec["candidates"]] == [2, 4, 6, 8]


def test_candidate_predictions_on_their_training_rows_are_never_kept(world):
    a = world["artifacts"]
    for c in world["record"]["candidates"]:
        trained = a["hold"]["date"].to_numpy() < c["trained_before"]
        p = a["preds"][c["id"]]
        assert np.isnan(p[trained]).all() and not np.isnan(p[~trained]).any()


def test_every_served_prediction_comes_from_a_model_trained_on_earlier_dates(world):
    a, rec = world["artifacts"], world["record"]
    first = {b["name"]: b["first"] for b in rec["schedule"]}
    for s, by_block in a["served"].items():
        for block, model in by_block.items():
            assert a["cutoffs"][model] < first[block], (s, block, model)
    for s in X.STRATEGIES:
        assert not np.isnan(a["strategy_preds"][s]).any()
    assert rec["temporal_audit"]["violations"] == 0


def test_event_log_is_chronological(world):
    events = world["record"]["events"]
    order = [(e["event"], e.get("block") or e.get("at_start_of")) for e in events]
    for k, name in enumerate(["W1", "W2", "W3", "W4"], start=1):
        train = order.index(("train", name))
        predict = order.index(("predict", name))
        done = order.index(("block_completed", name))
        decided = order.index(("gate", name))
        assert train < predict < done < decided
        assert events[train]["candidate"] == f"C{k}"


def test_states_of_a_match_are_never_split(world):
    hold = world["artifacts"]["hold"]
    for c in world["record"]["candidates"]:
        used = hold[hold["date"] < c["trained_before"]]
        for mid in used["match_id"].unique():
            assert (used["match_id"] == mid).sum() == (hold["match_id"] == mid).sum()
        assert c["training_2026_states"] == len(used)


def test_preprocessing_is_fitted_on_training_rows_only(world):
    cfg, train, hold = world["cfg"], world["train"], world["artifacts"]["hold"]
    completed = hold[hold["date"] < "2026-04-08"]
    pipe = X.fit_candidate(cfg, train, completed)
    rows = pd.concat([train, completed])
    scaler = pipe.named_steps["preprocess"].named_transformers_["numeric"]
    np.testing.assert_allclose(scaler.mean_, rows[list(NUMERIC_FEATURES)].mean().to_numpy())
    assert list(pipe.feature_names_in_) == list(FEATURE_COLUMNS)
    for leak in ("match_id", "label", "outcome", "date", "target", "state_index"):
        assert leak not in pipe.feature_names_in_


def test_a_candidate_without_2026_data_is_the_champion(world):
    cfg, train, hold = world["cfg"], world["train"], world["artifacts"]["hold"]
    control = X.fit_candidate(cfg, train, hold.iloc[0:0])
    np.testing.assert_array_equal(M.predict(control, hold), world["artifacts"]["preds"]["C0"])


# --- strategies ----------------------------------------------------------------------------------------

def test_strategy_logic_follows_the_design(world):
    served = world["artifacts"]["served"]
    assert served["A"] == {f"W{i}": "C0" for i in range(5)}
    assert served["C"] == {"W0": "C0", "W1": "C1", "W2": "C2", "W3": "C3", "W4": "C4"}
    assert "C4" not in served["B"].values()                            # the report-only gate never deploys
    assert served["B"]["W0"] == served["B"]["W1"] == "C0"              # nothing can serve before passing a gate


@pytest.mark.parametrize("always", [True, False])
def test_shadow_mode_and_report_only_gate(world, monkeypatch, always):
    """With a gate that always passes, C_k serves from block k+1; with one that never passes, B equals A."""
    def fake_gate(rows, p_candidate, p_live, cfg):
        return {"matches": int(rows["match_id"].nunique()), "states": len(rows), "passed": always,
                "decision": "passed" if always else "rejected (inconclusive)", "criteria": {}}
    monkeypatch.setattr(X, "gate", fake_gate)
    record, a = X.run_experiment(world["cfg"], world["data_dir"], world["models"], verify_inputs=False)
    if always:
        assert a["served"]["B"] == {"W0": "C0", "W1": "C0", "W2": "C1", "W3": "C2", "W4": "C3"}
        assert record["promotions"] == 3 and record["report_only_gates"][0]["candidate"] == "C4"
    else:
        assert set(a["served"]["B"].values()) == {"C0"}
        np.testing.assert_array_equal(a["strategy_preds"]["B"], a["strategy_preds"]["A"])
        assert record["promotions"] == 0 and record["rejections"] == 3


def test_failed_candidates_cannot_touch_the_champion(world):
    before = {p: p.read_bytes() for p in (REPO_ROOT / "models").rglob("*") if p.is_file()}
    out = world["tmp"] / "outputs"
    rec = copy.deepcopy(world["record"])
    X.write_artifacts(world["cfg"], rec, world["artifacts"], out, world["models"])
    assert sorted(p.name for p in (out / "candidates").iterdir()) == ["C1.joblib", "C2.joblib", "C3.joblib", "C4.joblib"]
    assert {p: p.read_bytes() for p in (REPO_ROOT / "models").rglob("*") if p.is_file()} == before
    with pytest.raises(X.ExperimentError, match="never be written into models"):
        X.write_artifacts(world["cfg"], rec, world["artifacts"], world["models"] / "x", world["models"])


# --- gate rule -------------------------------------------------------------------------------------------

def gate_rows(n_matches: int, states: int = 20):
    ids = np.repeat([str(i) for i in range(n_matches)], states)
    labels = np.repeat([i % 2 for i in range(n_matches)], states)
    return pd.DataFrame({"match_id": ids, "label": labels})


@pytest.mark.parametrize("cand_conf, live_conf, decision", [
    (0.9, 0.6, "passed"),                        # much sharper on the right side: clearly better
    (0.601, 0.6, "rejected (inconclusive)"),     # better, but by less than 0.005 log-loss: not clearly
    (0.4, 0.6, "rejected (regression)"),         # worse on every match
])
def test_gate_decisions(world, cand_conf, live_conf, decision):
    rows = gate_rows(14)
    y = rows["label"].to_numpy()
    toward = lambda c: np.where(y == 1, c, 1 - c)  # noqa: E731
    g = X.gate(rows, toward(cand_conf), toward(live_conf), X.load_config(REAL_CONFIG))
    assert g["decision"] == decision and g["passed"] == (decision == "passed")


def test_gate_needs_enough_matches_and_ignores_accuracy(world):
    cfg = X.load_config(REAL_CONFIG)
    rows = gate_rows(11)
    y = rows["label"].to_numpy()
    p = np.where(y == 1, 0.9, 0.1)
    g = X.gate(rows, p, np.full(len(rows), 0.5), cfg)
    assert g["decision"] == "no decision (too few matches)" and not g["passed"]
    rows = gate_rows(14)
    y = rows["label"].to_numpy()
    toward = lambda c: np.where(y == 1, c, 1 - c)  # noqa: E731
    # the candidate is right on every match (barely); the live model is very sure and right on 8, wrong on 6:
    # much better accuracy, much worse log-loss, so it is rejected
    confident = np.repeat(np.arange(14) < 8, 20)
    g = X.gate(rows, toward(0.51), np.where(confident, toward(0.99), toward(0.49)), cfg)
    assert g["differences"]["accuracy"]["difference"] == pytest.approx(6 / 14)
    assert g["decision"] == "rejected (regression)" and not g["passed"]


def test_gate_calibration_guardrail(world):
    cfg = X.load_config(REAL_CONFIG)
    cfg["gate"]["ece_state_weighted"]["max_increase"] = -1.0           # impossible to satisfy
    rows = gate_rows(14)
    y = rows["label"].to_numpy()
    g = X.gate(rows, np.where(y == 1, 0.9, 0.1), np.where(y == 1, 0.6, 0.4), cfg)
    assert g["decision"] == "rejected (calibration guardrail)" and not g["passed"]


# --- metrics ---------------------------------------------------------------------------------------------

def test_pooled_metrics_come_from_pooled_predictions(world):
    rec, a = world["record"], world["artifacts"]
    mask = np.isin(a["row_block"], ["W1", "W2", "W3", "W4"])
    for s in X.STRATEGIES:
        direct = M.metrics(a["hold"][mask], a["strategy_preds"][s][mask])
        pooled = rec["pooled"]["metrics"][s]
        assert pooled["ece"] == pytest.approx(direct["ece"])
        assert pooled["match_weighted"] == pytest.approx(direct["match_weighted"])
        assert pooled["calibration"] == json.loads(json.dumps(direct["calibration"]))
    blocks = [b["metrics"]["A"]["ece"]["state_weighted"] for b in rec["metrics_by_block"][1:]]
    assert rec["pooled"]["metrics"]["A"]["ece"]["state_weighted"] != pytest.approx(np.mean(blocks))


def test_match_weighted_calibration_weights_matches_equally(world):
    a = world["artifacts"]
    rows = a["hold"]
    m = X.evaluate_rows(rows, a["preds"]["C0"], 10)
    assert m["observed"]["match_weighted"] == pytest.approx(rows.groupby("match_id")["label"].first().mean())
    assert m["ece"]["match_weighted"] == pytest.approx(M.metrics(rows, a["preds"]["C0"])["ece"]["match_weighted"])


# --- run discipline -------------------------------------------------------------------------------------

def test_a_second_run_and_a_changed_config_are_refused(tmp_path, monkeypatch):
    record = tmp_path / "results.json"
    monkeypatch.setattr(X, "RECORD_PATH", record)
    record.write_text(json.dumps({"config": {"sha256": "sha256:" + "0" * 64}}))
    monkeypatch.setattr(X, "run_experiment", lambda *a, **k: pytest.fail("must not run"))
    with pytest.raises(SystemExit, match="already run"):
        X.main([])
    with pytest.raises(SystemExit, match="changed after the experiment"):
        X.main(["--reproduce"])


def test_report_renders_from_the_record(world, tmp_path):
    rec = copy.deepcopy(world["record"])
    rec["generated_at"] = "2026-12-07T00:00:00Z"
    rec["inputs"]["champion"]["config_id"] = "logistic_regression|state|scaler=standard|C=0.001"
    X.write_outputs(rec, tmp_path / "report.md", tmp_path / "figures")
    text = (tmp_path / "report.md").read_text()
    for heading in ("## Answer in brief", "## Methodology", "## Checkpoint schedule and training data",
                    "## Promotion and rejection history", "## Frozen vs adaptive: pooled W1–W4", "## By block",
                    "## Calibration (pooled W1–W4)", "## Relation to M8.2", "## Uncertainty and limitations",
                    "## Should adaptive learning join the MLOps architecture?"):
        assert heading in text
    assert len(list((tmp_path / "figures").glob("*.png"))) == 4


# --- the recorded run (training machine only) -------------------------------------------------------

@pytest.mark.snapshot
@pytest.mark.skipif(not (X.RECORD_PATH.is_file() and (REPO_ROOT / "data" / "processed" / "states-v2" / "holdout.csv").is_file()),
                    reason="needs the recorded experiment and the M3 build")
def test_the_recorded_experiment_reproduces_and_writes_nothing():
    tracked = [X.RECORD_PATH, X.REPORT_PATH, *sorted(X.FIGURE_DIR.glob("*.png"))]
    before = {p: p.read_bytes() for p in tracked}
    assert X.main(["--reproduce"]) == 0
    assert {p: p.read_bytes() for p in tracked} == before
