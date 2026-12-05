"""M4: train Logistic Regression and XGBoost on the M3 chase states, select one on the 2023 validation split.

Usage (from the repository root, after `python ml/build_datasets.py`):

    python ml/train_models.py [--config ml/configs/m4.yaml]

Steps:
1. Load train (2008-2022) and validation (2023) rows. The test and hold-out files are not read here.
2. Grid search: every configuration in the config file is fitted on **train only** (both weightings) and
   scored on validation with the contract metrics (ipl_core.metrics).
3. Select the best configuration of each algorithm, and the overall model, by the lowest validation
   match-weighted log-loss (contract primary metric).
4. Refit the selected configurations, check that they reproduce the search predictions, and save them.
5. Validation analyses: base rate, weighting experiment, paired bootstrap, calibration, unseen venues,
   chase stage, wickets remaining, required run rate.
6. Write `selection.json`: the frozen configuration that ml/evaluate_test.py evaluates on test once.

Outputs: ml/outputs/m4/ (gitignored: models, search results, predictions, log, selection) and the tracked
report ml/reports/m4-model-report.md with ml/reports/figures/m4/validation-calibration.png.
Refuses to run once the test set has been evaluated for the experiment (no re-tuning after test).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
import time
import warnings
from itertools import product
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import yaml
from sklearn.exceptions import ConvergenceWarning

import modeling as M
import model_report as R
from ipl_core import FEATURE_COLUMNS, FEATURE_VERSION
from snapshot import REPO_ROOT

DEFAULT_CONFIG = REPO_ROOT / "ml" / "configs" / "m4.yaml"
REPORT_PATH = REPO_ROOT / "ml" / "reports" / "m4-model-report.md"
FIGURES = REPO_ROOT / "ml" / "reports" / "figures" / "m4"
LR, XGB = "logistic_regression", "xgboost"
log = logging.getLogger("m4")


def setup_logging(path: Path) -> None:
    log.handlers.clear()
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    for handler in (logging.FileHandler(path, mode="w", encoding="utf-8"), logging.StreamHandler(sys.stdout)):
        handler.setFormatter(fmt)
        log.addHandler(handler)


def rel(path: Path) -> str:
    """Repository-relative path when inside the repository, else absolute (tests use temporary dirs)."""
    return str(path.relative_to(REPO_ROOT)) if path.is_relative_to(REPO_ROOT) else str(path)


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------------------------------
# Search
# --------------------------------------------------------------------------------------------------

def lr_configs(cfg: dict) -> list[dict]:
    c = cfg["logistic_regression"]
    return [{"scaler": s, "C": C} for s, C in product(c["scaler"], c["C"])]


def xgb_configs(cfg: dict) -> list[dict]:
    c = cfg["xgboost"]
    return [{"max_depth": d, "learning_rate": lr, "min_child_weight": w}
            for d, lr, w in product(c["max_depth"], c["learning_rate"], c["min_child_weight"])]


def xgb_params(cfg: dict, config: dict, n_estimators: int) -> dict:
    c = cfg["xgboost"]
    return {**config, "n_estimators": n_estimators, "subsample": c["subsample"],
            "colsample_bytree": c["colsample_bytree"], "reg_lambda": c["reg_lambda"],
            "tree_method": c["tree_method"], "n_jobs": c["n_jobs"]}


def build_lr(cfg: dict, config: dict):
    c = cfg["logistic_regression"]
    return M.logistic_regression(config["C"], config["scaler"], cfg["seed"], c["quantiles"], c["max_iter"])


def config_id(algorithm: str, weighting: str, params: dict) -> str:
    return f"{algorithm}|{weighting}|" + "|".join(f"{k}={v}" for k, v in params.items())


def search(cfg: dict, train: pd.DataFrame, val: pd.DataFrame) -> tuple[pd.DataFrame, dict, dict]:
    """Fit every configuration on train, score on validation. Returns (results, predictions, specs)."""
    bins = cfg["evaluation"]["calibration_bins"]
    rows, preds, specs = [], {}, {}
    order = 0

    def record(algorithm, weighting, params, probs, seconds, warned):
        nonlocal order
        cid = config_id(algorithm, weighting, params)
        m = M.metrics(val, probs, bins)
        rows.append({"order": order, "config_id": cid, "algorithm": algorithm, "weighting": weighting,
                     **{f"param_{k}": v for k, v in params.items()},
                     **{f"val_mw_{k}": v for k, v in m["match_weighted"].items()},
                     **{f"val_sw_{k}": v for k, v in m["state_weighted"].items()},
                     "val_ece_states": m["ece"]["state_weighted"], "val_ece_matches": m["ece"]["match_weighted"],
                     "fit_seconds": round(seconds, 2), "convergence_warning": warned})
        preds[cid] = probs
        specs[cid] = (algorithm, weighting, params)
        order += 1

    n_max = max(cfg["xgboost"]["n_estimators"])
    for weighting in cfg["weighting"]:
        w = M.training_weights(train, weighting)
        for config in lr_configs(cfg):
            start = time.perf_counter()
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", ConvergenceWarning)
                pipe = M.fit(build_lr(cfg, config), train, w)
            warned = any(issubclass(x.category, ConvergenceWarning) for x in caught)
            record(LR, weighting, config, M.predict(pipe, val), time.perf_counter() - start, warned)
            log.info("%s val MW log-loss %.4f%s", rows[-1]["config_id"], rows[-1]["val_mw_log_loss"],
                     " (convergence warning)" if warned else "")
        for config in xgb_configs(cfg):
            start = time.perf_counter()
            pipe = M.fit(M.xgboost(xgb_params(cfg, config, n_max), cfg["seed"]), train, w)
            seconds = time.perf_counter() - start
            xt = pipe[:-1].transform(M.feature_frame(val))
            for n in cfg["xgboost"]["n_estimators"]:
                probs = pipe[-1].predict_proba(xt, iteration_range=(0, n))[:, 1]
                record(XGB, weighting, {**config, "n_estimators": n}, probs, seconds, False)
                log.info("%s val MW log-loss %.4f", rows[-1]["config_id"], rows[-1]["val_mw_log_loss"])
    return pd.DataFrame(rows), preds, specs


def best(results: pd.DataFrame, algorithm: str | None = None, weighting: str | None = None) -> str:
    """Lowest validation match-weighted log-loss; ties broken by MW Brier, then search order."""
    r = results
    if algorithm:
        r = r[r["algorithm"] == algorithm]
    if weighting:
        r = r[r["weighting"] == weighting]
    return r.sort_values(["val_mw_log_loss", "val_mw_brier", "order"]).iloc[0]["config_id"]


def refit(cfg: dict, spec: tuple, train: pd.DataFrame):
    algorithm, weighting, params = spec
    w = M.training_weights(train, weighting)
    if algorithm == LR:
        return M.fit(build_lr(cfg, params), train, w)
    config = {k: v for k, v in params.items() if k != "n_estimators"}
    return M.fit(M.xgboost(xgb_params(cfg, config, params["n_estimators"]), cfg["seed"]), train, w)


# --------------------------------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------------------------------

def run(config_path: Path) -> dict:
    cfg = yaml.safe_load(config_path.read_text())
    out = REPO_ROOT / cfg["output_dir"]
    if (out / "test_results.json").exists():
        raise SystemExit(f"{out}: the test set has already been evaluated for experiment {cfg['experiment']!r}. "
                         "Re-tuning after test evaluation is not allowed; define a new experiment "
                         "(new name and output_dir) instead.")
    (out / "models").mkdir(parents=True, exist_ok=True)
    FIGURES.mkdir(parents=True, exist_ok=True)
    setup_logging(out / "train.log")
    data_dir = REPO_ROOT / cfg["data_dir"]
    versions = M.library_versions()
    log.info("experiment %s, seed %s, libraries %s", cfg["experiment"], cfg["seed"], versions)

    train, val = M.load_split(data_dir, "train"), M.load_split(data_dir, "validation")
    data_manifest = json.loads((data_dir / "manifest.json").read_text())
    log.info("train: %d states / %d matches; validation: %d states / %d matches", len(train),
             train["match_id"].nunique(), len(val), val["match_id"].nunique())
    bins = cfg["evaluation"]["calibration_bins"]
    p_base, base_wins, base_matches = M.base_rate_from_training(train)
    log.info("training base rate %.4f (%d / %d matches)", p_base, base_wins, base_matches)

    results, preds, specs = search(cfg, train, val)
    results.to_csv(out / "search_results.csv", index=False)

    chosen = {LR: best(results, LR), XGB: best(results, XGB)}
    selected_id = min(chosen.values(), key=lambda cid: tuple(
        results.loc[results["config_id"] == cid, ["val_mw_log_loss", "val_mw_brier", "order"]].iloc[0]))
    selected_algorithm = specs[selected_id][0]
    log.info("best LR %s; best XGB %s; selected %s", chosen[LR], chosen[XGB], selected_id)

    models, model_files = {}, {}
    for algorithm, cid in chosen.items():
        pipe = refit(cfg, specs[cid], train)
        again = M.predict(pipe, val)
        if not np.allclose(again, preds[cid], rtol=0, atol=1e-6):
            raise AssertionError(f"refitted {cid} does not reproduce its search predictions")
        path = out / "models" / f"{algorithm}.joblib"
        joblib.dump(pipe, path)
        models[algorithm] = pipe
        model_files[algorithm] = {"path": rel(path), "sha256": M.sha256_file(path),
                                  "config_id": cid}

    # ---- validation evaluation of the chosen models and the base rate
    val_probs = {LR: preds[chosen[LR]], XGB: preds[chosen[XGB]], "base_rate": np.full(len(val), p_base)}
    val_metrics = {k: M.metrics(val, p, bins) for k, p in val_probs.items()}
    train_metrics = {k: M.metrics(train, M.predict(models[k], train), bins) for k in (LR, XGB)}
    per_match = {k: M.per_match_frame(val, p) for k, p in val_probs.items()}
    boot = cfg["evaluation"]["bootstrap_resamples"]
    comparisons = {}
    for a, b in ((XGB, LR), (LR, "base_rate"), (XGB, "base_rate")):
        for metric in ("log_loss", "brier"):
            comparisons[f"{a} - {b} ({metric})"] = M.paired_bootstrap(per_match[a], per_match[b], metric, boot,
                                                                       cfg["seed"])
    weighting = {}
    for algorithm in (LR, XGB):
        ids = {wt: best(results, algorithm, wt) for wt in cfg["weighting"]}
        frames = {wt: M.per_match_frame(val, preds[cid]) for wt, cid in ids.items()}
        entry = {wt: {"config_id": cid, **M.summary(val, preds[cid])} for wt, cid in ids.items()}
        a, b = cfg["weighting"][1], cfg["weighting"][0]
        entry["bootstrap"] = {m: M.paired_bootstrap(frames[a], frames[b], m, boot, cfg["seed"])
                              for m in ("log_loss", "brier")}
        weighting[algorithm] = entry
    train_venues = sorted(train["venue"].unique())
    groups = {k: M.group_metrics(val, p, cfg["evaluation"]) for k, p in val_probs.items()}
    venues = {k: M.venue_metrics(val, p, set(train_venues)) for k, p in val_probs.items()}

    lr_pipe = models[LR]
    names = lr_pipe[:-1].get_feature_names_out()
    coefs = dict(zip(names, lr_pipe[-1].coef_[0]))
    numeric_coefficients = {n.split("__", 1)[1]: float(v) for n, v in coefs.items() if n.startswith("numeric__")}

    R.reliability_plot(FIGURES / "validation-calibration.png",
                       "Validation 2023: reliability of the chosen configurations",
                       [("Logistic Regression", val_metrics[LR]["calibration"]),
                        ("XGBoost", val_metrics[XGB]["calibration"])], p_base)

    pd.DataFrame({"match_id": val["match_id"], "state_index": val["state_index"], "label": val["label"],
                  "p_logistic_regression": val_probs[LR], "p_xgboost": val_probs[XGB],
                  "p_base_rate": val_probs["base_rate"]}).to_csv(out / "validation_predictions.csv", index=False)

    config_bytes = config_path.read_bytes()
    selection = {
        "experiment": cfg["experiment"],
        "frozen": True,
        "selection_rule": "lowest validation (2023) match-weighted log-loss; ties: match-weighted Brier",
        "selected": {"algorithm": selected_algorithm, "config_id": selected_id,
                     "weighting": specs[selected_id][1], "params": specs[selected_id][2],
                     "model": model_files[selected_algorithm]},
        "candidates": {a: {"config_id": cid, "weighting": specs[cid][1], "params": specs[cid][2],
                           "model": model_files[a]} for a, cid in chosen.items()},
        "seed": cfg["seed"],
        "config": {"path": rel(config_path), "sha256": sha256_bytes(config_bytes)},
        "feature_version": FEATURE_VERSION,
        "feature_columns": list(FEATURE_COLUMNS),
        "data": {"dir": cfg["data_dir"], "source": data_manifest["source"],
                 "manifest_sha256": M.sha256_file(data_dir / "manifest.json"),
                 "files": {n: data_manifest["files"][n]["sha256"] for n in ("train.csv", "validation.csv", "test.csv")}},
        "split": {"train_until": 2022, "validation": [2023], "test": [2024, 2025]},
        "base_rate": {"p": p_base, "chase_wins": base_wins, "training_matches": base_matches},
        "train_venues": train_venues,
        "libraries": versions,
        "validation": {k: {kk: v[kk] for kk in ("match_weighted", "state_weighted", "ece", "n_matches", "n_states")}
                       for k, v in val_metrics.items()},
    }
    (out / "selection.json").write_text(json.dumps(selection, indent=2) + "\n")
    results_blob = {"validation": val_metrics, "train": train_metrics, "comparisons": comparisons,
                    "weighting": weighting, "groups": groups, "venues": venues,
                    "lr_numeric_coefficients": numeric_coefficients}
    (out / "validation_results.json").write_text(json.dumps(results_blob, indent=2, default=float) + "\n")
    write_report(cfg, selection, results, results_blob, versions)
    log.info("selected %s; wrote %s", selected_id, rel(REPORT_PATH))
    return selection


# --------------------------------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------------------------------

def describe(cid: str) -> str:
    algorithm, weighting, *params = cid.split("|")
    return f"{'LR' if algorithm == LR else 'XGB'}, {weighting} weights, " + ", ".join(params)


def write_report(cfg: dict, selection: dict, results: pd.DataFrame, res: dict, versions: dict) -> None:
    v, t = res["validation"], res["train"]
    sel = selection["selected"]
    base = v["base_rate"]
    name = {LR: "Logistic Regression", XGB: "XGBoost", "base_rate": "Base rate"}
    out = [
        "# M4 model report: validation and selection",
        "",
        "Generated by `python ml/train_models.py`; do not edit by hand. The final one-time test evaluation "
        "is reported separately in `m4-test-report.md`.",
        "",
        f"- Experiment `{cfg['experiment']}`, config `{selection['config']['path']}` "
        f"(`{selection['config']['sha256'][:23]}…`), seed {cfg['seed']}",
        f"- Data: `{cfg['data_dir']}` (feature version {FEATURE_VERSION}); source archive "
        f"`{selection['data']['source']['archive_checksum'][:23]}…`",
        f"- Train 2008–2022: {t[LR]['n_matches']} matches, {t[LR]['n_states']:,} states. "
        f"Validation 2023: {v[LR]['n_matches']} matches, {v[LR]['n_states']:,} states. "
        "Test and the 2026 hold-out were not read.",
        f"- Model input: exactly `ipl_core.FEATURE_COLUMNS` ({', '.join(FEATURE_COLUMNS)}).",
        "- Libraries: " + ", ".join(f"{k} {val}" for k, val in versions.items()),
        "",
        "## Selected model (frozen)",
        "",
        f"**{name[sel['algorithm']]}**: {describe(sel['config_id'])}. Selection rule: "
        f"{selection['selection_rule']}. Fitted on the training split only.",
        "",
        "## Validation comparison (2023)",
        "",
        "MW = match-weighted (primary: per-match metric, then the mean over matches); SW = state-weighted "
        "(secondary). ECE uses 10 equal-width bins (states: each state weight 1; matches: each match total "
        "weight 1). \"vs base\" is the relative improvement over the training base rate; the contract's "
        "first-model gate asks for at least 10% in both MW log-loss and MW Brier.",
        "",
        R.table(R.metric_header(True), R.metric_rows([(name[k], v[k]) for k in (LR, XGB, "base_rate")], base)),
        "",
        f"Base rate p = {selection['base_rate']['p']:.4f} ({selection['base_rate']['chase_wins']} chase wins / "
        f"{selection['base_rate']['training_matches']} usable training matches, one count per match).",
        "",
        "Training-split (in-sample) metrics of the same models, to show the generalisation gap:",
        "",
        R.table(R.metric_header(False), R.metric_rows([(name[k], t[k]) for k in (LR, XGB)])),
        "",
        "### Paired match-level bootstrap on validation",
        "",
        f"Mean per-match difference (first minus second; negative favours the first), 95% interval over "
        f"{cfg['evaluation']['bootstrap_resamples']} resamples of the {v[LR]['n_matches']} validation matches.",
        "",
        R.table(["Comparison", "Mean difference", "95% interval", "Share of resamples < 0"],
                [[k.replace(LR, "LR").replace(XGB, "XGB"), f"{c['difference']:+.4f}",
                  f"[{c['ci95'][0]:+.4f}, {c['ci95'][1]:+.4f}]", R.pct(c["share_below_zero"])]
                 for k, c in res["comparisons"].items()]),
        "",
        "## Search results",
        "",
        f"{len(results)} configurations, each fitted on train and scored on validation "
        f"(`ml/outputs/m4/search_results.csv`). Best five per algorithm:",
        "",
    ]
    for algorithm in (LR, XGB):
        top = results[results["algorithm"] == algorithm].sort_values(["val_mw_log_loss", "val_mw_brier", "order"]).head(5)
        out += [R.table(["Configuration", "MW log-loss", "MW Brier", "SW log-loss", "ECE (states)"],
                        [[describe(r.config_id), R.f4(r.val_mw_log_loss), R.f4(r.val_mw_brier),
                          R.f4(r.val_sw_log_loss), R.f4(r.val_ece_states)] for r in top.itertuples()]), ""]
    warned = results[results["convergence_warning"]]
    out += [f"Logistic Regression convergence warnings: {len(warned)} configuration(s)"
            + (": " + ", ".join(describe(c) for c in warned["config_id"]) if len(warned) else "") + ".", ""]

    out += ["## Training weights: state vs match-balanced", "",
            "Best configuration of each algorithm under each weighting, on validation. The bootstrap row is "
            "match-balanced minus state weights (negative favours match-balanced).", ""]
    rows = []
    for algorithm in (LR, XGB):
        w = res["weighting"][algorithm]
        for wt in cfg["weighting"]:
            mw = w[wt]["match_weighted"]
            rows.append([name[algorithm], wt, describe(w[wt]["config_id"]), R.f4(mw["log_loss"]), R.f4(mw["brier"]),
                         R.f4(w[wt]["state_weighted"]["log_loss"])])
        for metric, c in w["bootstrap"].items():
            rows.append([name[algorithm], f"difference ({metric})", "", f"{c['difference']:+.4f}",
                         f"[{c['ci95'][0]:+.4f}, {c['ci95'][1]:+.4f}]", ""])
    out += [R.table(["Algorithm", "Weighting", "Best configuration", "MW log-loss", "MW Brier / 95% interval",
                     "SW log-loss"], rows), ""]

    curves = [(name[LR], v[LR]["calibration"]), (name[XGB], v[XGB]["calibration"])]
    header, rows = R.calibration_rows(curves)
    out += ["## Calibration (validation)", "", "![Validation reliability diagram](figures/m4/validation-calibration.png)",
            "", R.table(header, rows), ""]

    out += ["## Venues not represented in training (validation)", "",
            "Venues are used exactly as standardised in M3 (no merging or renaming). An unseen venue's one-hot "
            "column is all zeros (`handle_unknown=\"ignore\"`). Few matches per venue: treat these as indicative.",
            ""]
    header, rows = R.venue_rows([(name[k], res["venues"][k]) for k in (LR, XGB, "base_rate")])
    out += [R.table(header, rows), ""]

    out += ["## Match-state groups (validation, state-weighted within each group)", ""]
    titles = {"stage": "Chase stage (legal balls bowled)", "wickets_remaining": "Wickets remaining",
              "required_run_rate": "Required run rate"}
    for family, title in titles.items():
        header, rows = R.group_rows([(name[k], res["groups"][k]) for k in (LR, XGB)], family)
        out += [f"### {title}", "", R.table(header, rows), ""]

    coef = res["lr_numeric_coefficients"]
    out += ["## Logistic Regression numeric coefficients", "",
            f"Coefficients of the chosen LR on its scaled inputs ({sel['params'] if sel['algorithm'] == LR else selection['candidates'][LR]['params']}).",
            "", R.table(["Feature", "Coefficient"], [[k, f"{c:+.4f}"] for k, c in coef.items()]), ""]
    out += ["## Reproducing", "", "```bash", "python ml/train_models.py      # search, select, freeze, write this report",
            "python ml/evaluate_test.py     # once: final test evaluation of the frozen selection", "```", ""]
    REPORT_PATH.write_text("\n".join(out), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args(argv)
    run(args.config.resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
