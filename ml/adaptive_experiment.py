"""M8.2.1: chronological adaptation experiment on the 2026 season (research only).

Usage (from the repository root, on the training machine):

    python ml/adaptive_experiment.py                 run the pre-registered experiment once
    python ml/adaptive_experiment.py --reproduce     rerun in memory and confirm the recorded results; writes nothing
    python ml/adaptive_experiment.py --write-report  re-render the report and figures from the recorded results

The design is frozen in `ml/configs/m8-adaptive.yaml` (approved before any candidate was trained). Three strategies
start from the same champion and are compared on the same 2026 matches:

- **A, frozen:** the champion for every match.
- **B, gated adaptive:** at the start of each gate block k, candidate C_k is trained on 2008-2022 plus every
  usable 2026 match dated before the block. It predicts block k in shadow mode. At the end of the block the
  gate compares it with the live model on that block's matches; only if it passes does it serve from block k+1.
  The last block's gate is report-only.
- **C, always retrain:** C_k serves block k directly, with no gate (diagnostic).

Temporal rules enforced here and re-checked by ml/tests/test_adaptive_experiment.py:
- whole calendar dates only; a match is available for training from the date after it was played;
- a candidate's training matches are all dated before its first prediction, and never overlap any match it is
  evaluated on; all states of a match stay together;
- candidate predictions for rows dated before its cutoff are discarded (NaN), so they cannot be scored;
- every prediction a strategy serves comes from a model whose training data ends before that match's date.

Reuses the M4/M8.2 code: `modeling` (data loading, Pipeline, fitting, metrics, paired bootstrap),
`ipl_core.metrics` (ECE and bins, as in M8.2), `evaluate_holdout.check_champion` and `check_dataset`. Nothing is
written to `models/`; the champion, its metadata and the M8.2 record and report are only read.

Outputs: `ml/reports/m8-adaptive-results.json` (record and audit trail; its presence blocks a second run),
`ml/reports/m8-adaptive-report.md`, `ml/reports/figures/m8-adaptive/*.png`, and in the gitignored output directory
the candidate models, state-level predictions and the event log.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import yaml

import evaluate_holdout as H
import model_report as R
import modeling as M
from snapshot import REPO_ROOT

from ipl_core import FEATURE_COLUMNS
from ipl_core.metrics import calibration as calibration_bins

CONFIG_PATH = REPO_ROOT / "ml" / "configs" / "m8-adaptive.yaml"
MODELS_DIR = REPO_ROOT / "models"
M82_RECORD = REPO_ROOT / "ml" / "reports" / "m8-holdout-results.json"
RECORD_PATH = REPO_ROOT / "ml" / "reports" / "m8-adaptive-results.json"
REPORT_PATH = REPO_ROOT / "ml" / "reports" / "m8-adaptive-report.md"
FIGURE_DIR = REPO_ROOT / "ml" / "reports" / "figures" / "m8-adaptive"
STRATEGIES = ("A", "B", "C")
STRATEGY_NAMES = {"A": "A: frozen", "B": "B: gated adaptive", "C": "C: always retrain"}
CHAMPION_ID = "C0"
COMPARED_METRICS = ("log_loss", "brier", "accuracy")
VOLATILE = ("generated_at",)                     # not compared by --reproduce
VOLATILE_CANDIDATE = ("model_file", "model_file_sha256")   # written with the artifacts; pickled bytes may vary


class ExperimentError(Exception):
    """The data, schedule or models do not satisfy the pre-registered design; nothing is evaluated."""


def rel(path: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


# --------------------------------------------------------------------------------------------------
# Schedule
# --------------------------------------------------------------------------------------------------

def load_config(path: Path) -> dict:
    cfg = yaml.safe_load(Path(path).read_text())
    blocks = cfg["blocks"]
    roles = [b["role"] for b in blocks]
    if roles[0] != "warm_up" or roles[-1] != "gate_report_only" or set(roles[1:-1]) - {"gate"}:
        raise ExperimentError(f"blocks must be warm_up, gate..., gate_report_only; got {roles}")
    for b in blocks:
        b["first"], b["last"] = str(b["first"]), str(b["last"])
        if b["first"] > b["last"]:
            raise ExperimentError(f"block {b['name']} ends before it starts")
    for prev, nxt in zip(blocks, blocks[1:]):
        if nxt["first"] <= prev["last"]:
            raise ExperimentError(f"blocks {prev['name']} and {nxt['name']} overlap")
    if cfg["availability"] != "next_date":
        raise ExperimentError("only the next_date availability rule is implemented")
    if cfg["candidates"]["training_splits"] != ["train"]:
        raise ExperimentError("candidates train on the 2008-2022 train split only")
    return cfg


def assign_blocks(match_dates: pd.Series, cfg: dict) -> pd.Series:
    """match id -> block name. Every match falls in exactly one block, block counts are as pre-registered."""
    def block_of(d: str) -> str | None:
        found = [b["name"] for b in cfg["blocks"] if b["first"] <= d <= b["last"]]
        return found[0] if len(found) == 1 else None

    blocks = match_dates.map(block_of)
    if blocks.isna().any():
        raise ExperimentError(f"matches outside every block: {sorted(blocks[blocks.isna()].index)}")
    counts = blocks.value_counts().to_dict()
    expected = {k: int(v) for k, v in cfg["expected_matches"].items()}
    if {b["name"]: counts.get(b["name"], 0) for b in cfg["blocks"]} != expected:
        raise ExperimentError(f"matches per block {counts} differ from the pre-registered {expected}")
    return blocks


def gate_blocks(cfg: dict) -> list[dict]:
    return [b for b in cfg["blocks"] if b["role"] != "warm_up"]


def candidate_id(k: int) -> str:
    return f"C{k}"


# --------------------------------------------------------------------------------------------------
# Candidates
# --------------------------------------------------------------------------------------------------

def fit_candidate(cfg: dict, train: pd.DataFrame, completed: pd.DataFrame):
    """The champion's M4 configuration fitted on 2008-2022 plus the given completed 2026 rows. The scaler and the
    one-hot encoder are fitted inside the Pipeline, so only on these rows."""
    m = cfg["candidates"]["model"]
    if m["algorithm"] != "logistic_regression":
        raise ExperimentError("the experiment re-fits the champion's Logistic Regression only")
    rows = pd.concat([train, completed], ignore_index=True) if len(completed) else train
    pipe = M.logistic_regression(m["C"], m["scaler"], cfg["seed"], m["quantiles"], m["max_iter"])
    return M.fit(pipe, rows, M.training_weights(rows, m["weighting"]))


def parameters_sha256(pipe) -> str:
    """A fingerprint of everything fitted (scaler, categories, coefficients), stable across processes."""
    pre = pipe.named_steps["preprocess"]
    num, cat, lr = pre.named_transformers_["numeric"], pre.named_transformers_["categorical"], pipe.named_steps["model"]
    h = hashlib.sha256()
    for arr in (num.mean_, num.scale_, lr.coef_, lr.intercept_):
        h.update(np.ascontiguousarray(arr, dtype=np.float64).tobytes())
    for cats in cat.categories_:
        h.update("\x1f".join(map(str, cats)).encode() + b"\x1e")
    return "sha256:" + h.hexdigest()


# --------------------------------------------------------------------------------------------------
# Gate
# --------------------------------------------------------------------------------------------------

def gate(rows: pd.DataFrame, p_candidate: np.ndarray, p_live: np.ndarray, cfg: dict) -> dict:
    """The pre-registered promotion rule on one block: candidate minus live model on the same matches."""
    g = cfg["gate"]
    bins = cfg["evaluation"]["calibration_bins"]
    n = int(rows["match_id"].nunique())
    out = {"matches": n, "states": int(len(rows))}
    if n < g["min_matches"]:
        return {**out, "passed": False, "decision": "no decision (too few matches)", "criteria": {}}
    cand_pm, live_pm = M.per_match_frame(rows, p_candidate), M.per_match_frame(rows, p_live)
    diff = {m: M.paired_bootstrap(cand_pm, live_pm, m, g["bootstrap_resamples"], cfg["seed"])
            for m in COMPARED_METRICS}
    mc, ml = M.metrics(rows, p_candidate, bins), M.metrics(rows, p_live, bins)
    ll, br = diff["log_loss"], diff["brier"]
    criteria = {
        "log_loss_clearly_better": bool(ll["difference"] <= g["log_loss"]["max_mean_difference"]
                                        and ll["ci95"][1] < g["log_loss"]["ci95_upper_below"]),
        "brier_not_worse": bool(br["ci95"][1] <= g["brier"]["ci95_upper_at_most"]),
        "ece_not_materially_worse": bool(mc["ece"]["state_weighted"]
                                         <= ml["ece"]["state_weighted"] + g["ece_state_weighted"]["max_increase"]),
    }
    passed = all(criteria.values())
    if passed:
        decision = "passed"
    elif ll["ci95"][0] > 0 or br["ci95"][0] > 0:
        decision = "rejected (regression)"
    elif criteria["log_loss_clearly_better"] and criteria["brier_not_worse"]:
        decision = "rejected (calibration guardrail)"
    else:
        decision = "rejected (inconclusive)"
    return {**out, "passed": passed, "decision": decision, "criteria": criteria, "differences": diff,
            "candidate_metrics": summary(mc), "live_metrics": summary(ml)}


def summary(m: dict) -> dict:
    return {k: m[k] for k in ("match_weighted", "state_weighted", "ece", "n_matches", "n_states")}


# --------------------------------------------------------------------------------------------------
# Metrics
# --------------------------------------------------------------------------------------------------

def evaluate_rows(rows: pd.DataFrame, p: np.ndarray, bins: int) -> dict:
    """ipl_core.metrics on these rows (M8.2's implementation), plus match-weighted bins, mean prediction and the
    observed chase-win rate in both weightings. Pooled sets are passed as pooled rows, never averaged."""
    p = np.asarray(p, dtype=float)
    if np.isnan(p).any():
        raise ExperimentError("a prediction to be scored is missing (a model scored rows it trained on?)")
    m = M.metrics(rows, p, bins)
    labels = rows["label"].to_numpy()
    sizes = rows.groupby("match_id")["match_id"].transform("size").to_numpy()
    mw_bins = calibration_bins([float(x) for x in p], labels.tolist(), (1.0 / sizes).tolist(), bins=bins)
    frame = pd.DataFrame({"match_id": rows["match_id"].to_numpy(), "p": p, "y": labels})
    by_match = frame.groupby("match_id").agg(p=("p", "mean"), y=("y", "first"))
    m["calibration_match_weighted"] = [{k: b[k] for k in ("bin", "count", "mean_predicted", "observed")}
                                       for b in mw_bins]
    m["mean_predicted"] = {"state_weighted": float(p.mean()), "match_weighted": float(by_match["p"].mean())}
    m["observed"] = {"state_weighted": float(labels.mean()), "match_weighted": float(by_match["y"].mean())}
    return m


# --------------------------------------------------------------------------------------------------
# The experiment
# --------------------------------------------------------------------------------------------------

def run_experiment(cfg: dict, data_dir: Path, models_dir: Path, *, verify_inputs: bool = True) -> tuple[dict, dict]:
    """Returns (record, artifacts). Writes nothing."""
    bins = cfg["evaluation"]["calibration_bins"]
    bundle, champion = H.check_champion(models_dir)
    if bundle.version != cfg["champion"]:
        raise ExperimentError(f"the current champion is {bundle.version}, the experiment starts from {cfg['champion']}")
    inputs = {"champion": champion}
    if verify_inputs:
        inputs["dataset"] = H.check_dataset(data_dir, bundle)
        m82 = json.loads(M82_RECORD.read_text())
        if m82["integrity"]["dataset"]["holdout_csv_sha256"] != inputs["dataset"]["holdout_csv_sha256"]:
            raise ExperimentError("holdout.csv is not the file evaluated in M8.2")
        inputs["m82_record"] = {"path": rel(M82_RECORD), "sha256": M.sha256_file(M82_RECORD)}

    train = M.load_split(data_dir, "train")               # 2008-2022, as the champion; refuses any other use
    hold = M._read_split(data_dir, "holdout")             # 2026 rows (checksum-verified, non-terminal, labelled)
    match_dates = hold.groupby("match_id", sort=False)["date"].first()
    block_of_match = assign_blocks(match_dates, cfg)
    row_block = hold["match_id"].map(block_of_match).to_numpy()
    blocks = cfg["blocks"]

    # The champion, through the runtime path and the pipeline (identical), and an exact re-fit with no 2026 data.
    p0 = M.predict(bundle.pipeline, hold)
    if not np.array_equal(p0, np.array(bundle.predict_proba(hold[list(FEATURE_COLUMNS)].to_dict("records")))):
        raise ExperimentError("Bundle.predict_proba and the champion pipeline disagree")
    control = fit_candidate(cfg, train, hold.iloc[0:0])
    if not np.array_equal(M.predict(control, hold), p0):
        raise ExperimentError("re-fitting the champion configuration without 2026 data does not reproduce it")

    preds = {CHAMPION_ID: p0}
    cutoffs = {CHAMPION_ID: "2022-12-31"}                 # the champion's training data ends with the 2022 season
    candidates, pipelines, events, train_events = [], {}, [], {}
    for k, block in enumerate(gate_blocks(cfg), start=1):
        cid = candidate_id(k)
        completed_mask = (hold["date"] < block["first"]).to_numpy()   # next_date rule: played before the block
        completed = hold[completed_mask]
        later = set(hold.loc[~completed_mask, "match_id"])
        used = set(completed["match_id"])
        if used & later:
            raise ExperimentError(f"{cid}: matches both in training and later: {sorted(used & later)}")
        if len(completed) and completed["date"].max() >= block["first"]:
            raise ExperimentError(f"{cid}: training data reaches into block {block['name']}")
        pipe = fit_candidate(cfg, train, completed)
        p = M.predict(pipe, hold)
        p[completed_mask] = np.nan                         # rows it trained on can never be scored
        preds[cid], pipelines[cid] = p, pipe
        cutoffs[cid] = completed["date"].max() if len(completed) else "2022-12-31"
        state_counts = completed.groupby("match_id").size()
        candidates.append({
            "id": cid, "trained_at_start_of": block["name"], "trained_before": block["first"],
            "training_2026_last_date": cutoffs[cid],
            "training_2026_matches": int(len(state_counts)), "training_2026_states": int(len(completed)),
            "training_2026_match_ids": sorted(used, key=lambda m: (match_dates[m], int(m))),
            "training_matches_total": int(train["match_id"].nunique() + len(state_counts)),
            "training_states_total": int(len(train) + len(completed)),
            "share_2026_states": float(len(completed) / (len(train) + len(completed))),
            "gate_block": block["name"], "gate_role": block["role"],
            "parameters_sha256": parameters_sha256(pipe),
        })
        train_events[cid] = {"event": "train", "candidate": cid, "at_start_of": block["name"],
                             "on_2026_matches_dated_before": block["first"],
                             "training_2026_matches": int(len(state_counts))}

    cand_by_block = {b["name"]: candidate_id(k) for k, b in enumerate(gate_blocks(cfg), start=1)}
    served = {s: {} for s in STRATEGIES}                   # strategy -> block -> model id
    gates, active = [], CHAMPION_ID
    for block in blocks:
        name = block["name"]
        mask = row_block == name
        served["A"][name] = CHAMPION_ID
        served["C"][name] = cand_by_block.get(name, CHAMPION_ID)
        served["B"][name] = active
        if name in cand_by_block:                          # trained when the block starts, from earlier dates only
            events.append(train_events[cand_by_block[name]])
        for s in STRATEGIES:
            events.append({"event": "predict", "block": name, "strategy": s, "model": served[s][name]})
        if name in cand_by_block:
            events.append({"event": "shadow_predict", "block": name, "candidate": cand_by_block[name]})
        events.append({"event": "block_completed", "block": name, "matches_available_for_training_from":
                       date.fromordinal(date.fromisoformat(block["last"]).toordinal() + 1).isoformat()})
        if name in cand_by_block:
            cid = cand_by_block[name]
            rows = hold[mask]
            g = gate(rows, preds[cid][mask], preds[active][mask], cfg)
            report_only = block["role"] == "gate_report_only"
            if g["passed"] and not report_only:
                action = f"promoted: {cid} serves from the next block"
            elif report_only:
                action = "report only: nothing follows this block, so nothing is deployed"
            else:
                action = f"rejected: {active} stays live"
            gates.append({"block": name, "candidate": cid, "live": active, "report_only": report_only,
                          "action": action, **g})
            events.append({"event": "gate", "block": name, "candidate": cid, "live": active,
                           "decision": g["decision"], "action": action})
            if g["passed"] and not report_only:
                active = cid

    strategy_preds = {}
    for s in STRATEGIES:
        p = np.full(len(hold), np.nan)
        for name, model in served[s].items():
            mask = row_block == name
            p[mask] = preds[model][mask]
        strategy_preds[s] = p
    record = assemble(cfg, inputs, hold, row_block, match_dates, block_of_match, candidates, gates, served,
                      strategy_preds, preds, cutoffs, events, bins)
    record["champion_base_rate"] = bundle.metadata["base_rate"]["p"]
    artifacts = {"hold": hold, "row_block": row_block, "strategy_preds": strategy_preds, "preds": preds,
                 "served": served, "pipelines": pipelines, "events": events, "cutoffs": cutoffs}
    return record, artifacts


def assemble(cfg, inputs, hold, row_block, match_dates, block_of_match, candidates, gates, served, strategy_preds,
             preds, cutoffs, events, bins) -> dict:
    ev = cfg["evaluation"]
    pooled_mask = np.isin(row_block, ev["pooled_blocks"])
    pooled = hold[pooled_mask]
    blocks = []
    for b in cfg["blocks"]:
        mask = row_block == b["name"]
        rows = hold[mask]
        ids = sorted(rows["match_id"].unique(), key=lambda m: (match_dates[m], int(m)))
        blocks.append({**b, "matches": len(ids), "states": int(mask.sum()), "match_ids": ids,
                       "models": {s: served[s][b["name"]] for s in STRATEGIES},
                       "metrics": {s: evaluate_rows(rows, strategy_preds[s][mask], bins) for s in STRATEGIES}})
    pooled_metrics = {s: evaluate_rows(pooled, strategy_preds[s][pooled_mask], bins) for s in STRATEGIES}
    per_match = {s: M.per_match_frame(pooled, strategy_preds[s][pooled_mask]) for s in STRATEGIES}
    comparisons = {f"{x}_minus_A": {m: M.paired_bootstrap(per_match[x], per_match["A"], m, ev["bootstrap_resamples"],
                                                          cfg["seed"]) for m in COMPARED_METRICS}
                   for x in ("B", "C")}
    comparisons["C_minus_B"] = {m: M.paired_bootstrap(per_match["C"], per_match["B"], m, ev["bootstrap_resamples"],
                                                      cfg["seed"]) for m in COMPARED_METRICS}

    # Every candidate on every block it never trained on (forward, shadow), against the champion.
    forward = []
    for c in candidates:
        cid = c["id"]
        first_block = c["gate_block"]
        names = [b["name"] for b in cfg["blocks"]]
        later = names[names.index(first_block):]
        mask = np.isin(row_block, later)
        rows = hold[mask]
        cpm, apm = M.per_match_frame(rows, preds[cid][mask]), M.per_match_frame(rows, preds[CHAMPION_ID][mask])
        per_block = []
        for name in later:
            bm = row_block == name
            per_block.append({"block": name,
                              "candidate": summary(M.metrics(hold[bm], preds[cid][bm], bins)),
                              "champion": summary(M.metrics(hold[bm], preds[CHAMPION_ID][bm], bins))})
        forward.append({"candidate": cid, "blocks": later, "matches": int(rows["match_id"].nunique()),
                        "minus_champion": {m: M.paired_bootstrap(cpm, apm, m, ev["bootstrap_resamples"], cfg["seed"])
                                           for m in COMPARED_METRICS},
                        "per_block": per_block})

    # Strategy B against A on the blocks served by each promoted model.
    after_promotion = []
    for g in gates:
        if g["passed"] and not g["report_only"]:
            names = [b["name"] for b in cfg["blocks"] if served["B"][b["name"]] == g["candidate"]]
            mask = np.isin(row_block, names)
            rows = hold[mask]
            bpm = M.per_match_frame(rows, strategy_preds["B"][mask])
            apm = M.per_match_frame(rows, strategy_preds["A"][mask])
            after_promotion.append({"candidate": g["candidate"], "served_blocks": names,
                                    "matches": int(rows["match_id"].nunique()),
                                    "B_minus_A": {m: M.paired_bootstrap(bpm, apm, m, ev["bootstrap_resamples"],
                                                                        cfg["seed"]) for m in COMPARED_METRICS}})

    # Audit: every served prediction came from a model trained only on earlier dates.
    violations = []
    for s in STRATEGIES:
        for name, model in served[s].items():
            first = next(b["first"] for b in cfg["blocks"] if b["name"] == name)
            if cutoffs[model] >= first:
                violations.append(f"{s} {name} {model}")
    if violations:
        raise ExperimentError(f"temporal violations: {violations}")

    promotions = [g for g in gates if g["passed"] and not g["report_only"]]
    return {
        "experiment": cfg["experiment"],
        "purpose": ("Research only: does retraining on completed 2026 matches improve predictions on later 2026 "
                    "matches? No candidate becomes the production champion (contract revision 9 proposal)."),
        "generated_at": None,
        "config": {"path": rel(CONFIG_PATH), "sha256": M.sha256_file(CONFIG_PATH), "approved": str(cfg["approved"])},
        "design": {k: cfg[k] for k in ("seed", "season", "availability", "candidates", "strategies", "gate",
                                       "evaluation")},
        "inputs": inputs,
        "schedule": [{k: b[k] for k in ("name", "first", "last", "role", "matches", "states", "match_ids", "models")}
                     for b in blocks],
        "candidates": candidates,
        "gates": gates,
        "promotions": len(promotions),
        "rejections": len([g for g in gates if not g["passed"] and not g["report_only"]]),
        "report_only_gates": [{"candidate": g["candidate"], "decision": g["decision"]} for g in gates if g["report_only"]],
        "metrics_by_block": [{"block": b["name"], "models": b["models"], "metrics": b["metrics"]} for b in blocks],
        "pooled": {"blocks": ev["pooled_blocks"], "matches": int(pooled["match_id"].nunique()),
                   "states": int(len(pooled)), "metrics": pooled_metrics, "comparisons": comparisons},
        "forward": forward,
        "after_promotion": after_promotion,
        "champion_base_rate": None,
        "temporal_audit": {"served_predictions_checked": sum(len(v) for v in served.values()), "violations": 0},
        "events": events,
        "libraries": M.library_versions(),
    }


# --------------------------------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------------------------------

def comparable(record: dict) -> dict:
    out = {k: v for k, v in record.items() if k not in VOLATILE}
    out["candidates"] = [{k: v for k, v in c.items() if k not in VOLATILE_CANDIDATE} for c in record["candidates"]]
    return out


def write_artifacts(cfg: dict, record: dict, artifacts: dict, output_dir: Path, models_dir: Path) -> None:
    output_dir = Path(output_dir).resolve()
    if output_dir == Path(models_dir).resolve() or Path(models_dir).resolve() in output_dir.parents:
        raise ExperimentError("experiment outputs must never be written into models/")
    (output_dir / "candidates").mkdir(parents=True, exist_ok=True)
    for c in record["candidates"]:
        path = output_dir / "candidates" / f"{c['id']}.joblib"
        joblib.dump(artifacts["pipelines"][c["id"]], path)
        c["model_file"] = rel(path)
        c["model_file_sha256"] = M.sha256_file(path)
    hold = artifacts["hold"]
    frame = pd.DataFrame({"match_id": hold["match_id"], "date": hold["date"], "block": artifacts["row_block"],
                          "state_index": hold["state_index"], "label": hold["label"]})
    for s in STRATEGIES:
        frame[f"p_{s}"] = artifacts["strategy_preds"][s]
        frame[f"model_{s}"] = [artifacts["served"][s][b] for b in artifacts["row_block"]]
    for cid, p in artifacts["preds"].items():
        frame[f"p_{cid}"] = p
    frame.to_csv(output_dir / "predictions.csv", index=False)
    (output_dir / "candidates.json").write_text(json.dumps(record["candidates"], indent=2) + "\n")
    with (output_dir / "events.jsonl").open("w") as f:
        for e in artifacts["events"]:
            f.write(json.dumps(e) + "\n")


def write_outputs(record: dict, report_path: Path, figure_dir: Path) -> None:
    import adaptive_report
    figure_dir.mkdir(parents=True, exist_ok=True)
    adaptive_report.figures(record, figure_dir)
    adaptive_report.write(record, report_path, figure_dir)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--reproduce", action="store_true", help="rerun in memory and compare; writes nothing")
    mode.add_argument("--write-report", action="store_true", help="re-render the report and figures from the record")
    args = parser.parse_args(argv)

    if args.write_report:
        if not RECORD_PATH.exists():
            raise SystemExit("no recorded results: the experiment has not been run")
        write_outputs(json.loads(RECORD_PATH.read_text()), REPORT_PATH, FIGURE_DIR)
        print(f"rewrote {rel(REPORT_PATH)} and {rel(FIGURE_DIR)} from {rel(RECORD_PATH)}")
        return 0
    if RECORD_PATH.exists() and not args.reproduce:
        raise SystemExit(f"{rel(RECORD_PATH)} exists: experiment already run. Use --reproduce to confirm it; a changed "
                         "design needs a new experiment name, config and output directory.")
    if args.reproduce:
        if not RECORD_PATH.exists():
            raise SystemExit("nothing to reproduce: the experiment has not been run")
        if json.loads(RECORD_PATH.read_text())["config"]["sha256"] != M.sha256_file(CONFIG_PATH):
            raise SystemExit(f"{rel(CONFIG_PATH)} changed after the experiment was run; refusing to compare")

    cfg = load_config(CONFIG_PATH)
    try:
        record, artifacts = run_experiment(cfg, REPO_ROOT / cfg["data_dir"], MODELS_DIR)
    except (ExperimentError, H.HoldoutCheckError) as exc:
        raise SystemExit(f"refusing to run: {exc}") from exc
    record = json.loads(json.dumps(record, default=float))

    if args.reproduce:
        recorded = json.loads(RECORD_PATH.read_text())
        same = json.dumps(comparable(record), sort_keys=True) == json.dumps(comparable(recorded), sort_keys=True)
        print("reproduced: identical experiment results" if same else "NOT reproduced: results differ")
        return 0 if same else 1

    record["generated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_artifacts(cfg, record, artifacts, REPO_ROOT / cfg["output_dir"], MODELS_DIR)
    write_outputs(record, REPORT_PATH, FIGURE_DIR)
    RECORD_PATH.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")   # last: marks the run done
    pooled = record["pooled"]["metrics"]
    print("pooled W1-W4 MW log-loss: " + ", ".join(f"{s} {pooled[s]['match_weighted']['log_loss']:.4f}" for s in STRATEGIES)
          + f"; promotions {record['promotions']}; report {rel(REPORT_PATH)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
