"""M8.2: one-time evaluation of the frozen champion model on the 2026 extra hold-out.

Usage (from the repository root, on the training machine):

    python ml/evaluate_holdout.py               evaluate once; refuses if the tracked record already exists
    python ml/evaluate_holdout.py --reproduce   recompute everything and confirm it matches the record
                                                (writes nothing)
    python ml/evaluate_holdout.py --write-report   rewrite the report and figure from the recorded results
                                                   (reads no data and makes no predictions)

Policy (contract revision 8): the 2026 season is evaluated exactly once, with the champion bundle that M4
selected on 2023 validation and evaluated once on the 2024-2025 test split. Afterwards 2026 is the
simulated-live demonstration set and is no longer an untouched hold-out. This script trains, tunes and selects
nothing: the model is loaded through `ipl_core.model` (the backend's path), its checksum must be the one M4
tested, and the results go to reports only, never to the bundle or to any training input. The record
`ml/reports/m8-holdout-results.json` is tracked, so a fresh clone refuses a second evaluation too.

Every input is verified before any prediction is made:
- the snapshot archive against `data/manifest.yaml` (archive and contents checksums), and the extracted 2026
  files against the archive (the simulated-live demo will serve those files);
- 2026 eligibility, re-derived from the archive with `ipl_core.parse` and compared with the M3 build and with
  the counts established in M8.1 (74 matches, 70 usable, the four exclusions in EXPECTED_EXCLUDED). Any
  difference stops the run; the eligibility rules themselves are `ipl_core`'s and are not restated here;
- `data/processed/states-v2/`: its manifest checksum as recorded in the bundle, `holdout.csv` against the
  manifest, and every 2026 state recomputed with `ipl_core.states`;
- the M4 test record (`ml/outputs/m4/test_results.json`, checksum in the bundle) for the comparison.

Methodology is M4's (`ml/configs/m4.yaml`, read only): `ipl_core.metrics` over non-terminal states in both
weightings, 10 equal-width calibration bins, the training base rate as the reference predictor, and the paired
match-level bootstrap.

Outputs: `ml/reports/m8-holdout-results.json` (the one-time record), `ml/reports/m8-holdout-report.md`,
`ml/reports/figures/m8/holdout-calibration.png` and the gitignored
`ml/outputs/m8-holdout/holdout_predictions.csv`.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

import model_report as R
import modeling as M
from download_data import contents_digest
from snapshot import REPO_ROOT, load_manifest, read_matches

from ipl_core import FEATURE_COLUMNS
from ipl_core.match import Match
from ipl_core.model import Bundle, load_champion
from ipl_core.parse import parse_match
from ipl_core.splits import HOLDOUT, SPLIT_SEASONS
from ipl_core.states import match_states

HOLDOUT_SEASON = SPLIT_SEASONS[HOLDOUT][0]
# Established in M8.1 and agreed before this evaluation. A different snapshot or rule change stops the run.
EXPECTED_MATCHES = 74
EXPECTED_USABLE = 70
EXPECTED_EXCLUDED = {                      # match id -> every exclusion reason, in ipl_core's order
    "1527685": ("no_result", "incomplete_data"),
    "1527686": ("reduced_overs",),
    "1529281": ("tie",),
    "1529293": ("dls_or_revised_target", "reduced_overs"),
}

CONFIG_PATH = REPO_ROOT / "ml" / "configs" / "m4.yaml"
DATA_DIR = REPO_ROOT / "data" / "processed" / "states-v2"
MODELS_DIR = REPO_ROOT / "models"
M4_DIR = REPO_ROOT / "ml" / "outputs" / "m4"
RECORD_PATH = REPO_ROOT / "ml" / "reports" / "m8-holdout-results.json"
REPORT_PATH = REPO_ROOT / "ml" / "reports" / "m8-holdout-report.md"
FIGURE_PATH = REPO_ROOT / "ml" / "reports" / "figures" / "m8" / "holdout-calibration.png"
OUTPUT_DIR = REPO_ROOT / "ml" / "outputs" / "m8-holdout"
VOLATILE = ("evaluated_at",)               # the only fields --reproduce does not compare
FLOAT_TOLERANCE = 1e-12
INTERVAL_METRICS = ("log_loss", "brier", "accuracy")
NAMES = {"logistic_regression": "Logistic Regression", "xgboost": "XGBoost", "base_rate": "Base rate"}
LABELS = {"log_loss": "log-loss", "brier": "Brier", "accuracy": "accuracy"}


class HoldoutCheckError(Exception):
    """An input is not what the one-time evaluation was agreed on; nothing is evaluated."""


def rel(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


# --------------------------------------------------------------------------------------------------
# Integrity checks
# --------------------------------------------------------------------------------------------------

def verify_snapshot(repo_root: Path = REPO_ROOT) -> tuple[dict[str, Match], dict]:
    """Check the archive and its contents against data/manifest.yaml and the extracted 2026 files against the
    archive. Returns the parsed matches of the hold-out season, by id."""
    manifest = load_manifest(repo_root / "data" / "manifest.yaml")
    archive = repo_root / manifest["archive"]["path"]
    pairs = read_matches(manifest, repo_root)                   # stops unless the archive checksum matches
    digest, n_json, _ = contents_digest(archive)
    if f"sha256:{digest}" != manifest["contents"]["checksum"] or n_json != manifest["contents"]["json_files"]:
        raise HoldoutCheckError("archive contents do not match data/manifest.yaml")
    season = {mid: m for mid, m in ((mid, parse_match(data, mid)) for mid, data in pairs)
              if m.season == HOLDOUT_SEASON}
    extracted = repo_root / manifest["contents"]["extract_dir"]
    differ = []
    with zipfile.ZipFile(archive) as zf:
        members = {Path(n).stem: n for n in zf.namelist() if n.endswith(".json")}
        for mid in season:
            path = extracted / f"{mid}.json"
            if not path.is_file() or path.read_bytes() != zf.read(members[mid]):
                differ.append(mid)
    if differ:
        raise HoldoutCheckError(f"extracted 2026 files differ from the archive: {sorted(differ)}")
    return season, {
        "archive": manifest["archive"]["path"],
        "archive_sha256": manifest["archive"]["checksum"],
        "contents_sha256": manifest["contents"]["checksum"],
        "json_files": n_json,
        "extracted_dir": manifest["contents"]["extract_dir"],
        "extracted_2026_files_identical": len(season),
    }


def check_eligibility(season: dict[str, Match], match_rows: list[dict], *, expected_matches: int | None = None,
                      expected_usable: int | None = None,
                      expected_excluded: dict[str, tuple[str, ...]] | None = None) -> dict:
    """The hold-out matches and their eligibility, from ipl_core and from the M3 build, must both equal what was
    agreed (by default EXPECTED_MATCHES, EXPECTED_USABLE, EXPECTED_EXCLUDED). Nothing is re-decided here: a
    mismatch stops the evaluation."""
    expected_matches = EXPECTED_MATCHES if expected_matches is None else expected_matches
    expected_usable = EXPECTED_USABLE if expected_usable is None else expected_usable
    expected_excluded = EXPECTED_EXCLUDED if expected_excluded is None else expected_excluded
    problems = []
    excluded = {mid: m.excluded_reasons for mid, m in season.items() if m.excluded_reasons}
    usable = sorted((m for m in season.values() if not m.excluded_reasons), key=lambda m: (m.date, int(m.match_id)))
    if len(season) != expected_matches:
        problems.append(f"{len(season)} matches in season {HOLDOUT_SEASON}, expected {expected_matches}")
    if len(usable) != expected_usable:
        problems.append(f"{len(usable)} usable matches, expected {expected_usable}")
    if excluded != {k: tuple(v) for k, v in expected_excluded.items()}:
        problems.append(f"excluded matches {excluded} differ from the agreed {expected_excluded}")
    m3 = {r["match_id"]: r for r in match_rows if r["split"] == HOLDOUT}
    if set(m3) != set(season):
        problems.append(f"the M3 build lists different hold-out matches: {sorted(set(m3) ^ set(season))}")
    for mid, m in season.items():
        row = m3.get(mid)
        if row is None:
            continue
        reasons = tuple(r for r in row["excluded_reasons"].split("|") if r)
        status = "excluded" if m.excluded_reasons else "usable"
        if row["status"] != status or reasons != m.excluded_reasons:
            problems.append(f"match {mid}: M3 build says {row['status']} {reasons}, ipl_core says {status} "
                            f"{m.excluded_reasons}")
    if problems:
        raise HoldoutCheckError("eligibility differs from the agreed hold-out: " + "; ".join(problems))
    won = sum(m.winner == m.chasing_team for m in usable)
    return {
        "season": HOLDOUT_SEASON,
        "matches": len(season),
        "usable": len(usable),
        "excluded": [{"match_id": mid, "date": season[mid].date.isoformat(), "reasons": list(reasons)}
                     for mid, reasons in sorted(excluded.items())],
        "chase_won_matches": won,
        "chase_lost_matches": len(usable) - won,
        "usable_ids": [m.match_id for m in usable],
    }


def check_states(usable: list[Match], df: pd.DataFrame, terminal_rows: list[dict]) -> dict:
    """Every hold-out row must be exactly the state ipl_core computes now; every match ends in its terminal state."""
    problems = []
    if set(df["match_id"]) != {m.match_id for m in usable}:
        problems.append("holdout.csv covers different matches than the usable hold-out")
    terminal = {r["match_id"]: r for r in terminal_rows if r["split"] == HOLDOUT}
    rows_by_match = dict(tuple(df.groupby("match_id", sort=False)))
    for m in usable:
        states = match_states(m)
        expected = [s for s in states if not s.is_terminal]
        rows = rows_by_match.get(m.match_id)
        if rows is None or len(rows) != len(expected):
            problems.append(f"match {m.match_id}: {0 if rows is None else len(rows)} rows, expected {len(expected)}")
            continue
        for s, (_, row) in zip(expected, rows.iterrows()):
            values = {"state_index": s.state_index, "label": s.label, **s.features()}
            for name, value in values.items():
                got = row[name]
                same = math.isclose(got, value, rel_tol=0, abs_tol=FLOAT_TOLERANCE) if isinstance(value, float) \
                    else got == value
                if not same:
                    problems.append(f"match {m.match_id} state {s.state_index}: {name} {got!r} != {value!r}")
                    break
        final = states[-1]
        t = terminal.get(m.match_id)
        if not final.is_terminal or t is None or t["outcome"] != final.outcome or int(t["label"]) != final.label:
            problems.append(f"match {m.match_id}: terminal state does not match terminal.csv")
    if problems:
        raise HoldoutCheckError("hold-out states differ from ipl_core: " + "; ".join(problems[:5]))
    return {"states": int(len(df)), "terminal_states": len(usable),
            "recomputed_with": "ipl_core.states.match_states (every value equal; floats within 1e-12)"}


def check_dataset(data_dir: Path, bundle: Bundle) -> dict:
    """The M3 build the champion was trained and tested on, unchanged, with the agreed hold-out counts."""
    manifest_path = data_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    problems = []
    recorded = bundle.metadata["dataset"]["states_manifest_sha256"]
    if M.sha256_file(manifest_path) != recorded:
        problems.append(f"{rel(manifest_path)} is not the build recorded in the bundle ({recorded[:23]}…)")
    if manifest["source"]["archive_checksum"] != load_manifest()["archive"]["checksum"]:
        problems.append("the M3 build was made from a different snapshot")
    split = manifest["splits"][HOLDOUT]
    wanted = {"matches": EXPECTED_MATCHES, "usable_matches": EXPECTED_USABLE,
              "excluded_matches": EXPECTED_MATCHES - EXPECTED_USABLE, "undecided_matches": 0}
    if any(split.get(k) != v for k, v in wanted.items()):
        problems.append(f"manifest hold-out counts { {k: split[k] for k in wanted} } differ from {wanted}")
    for name in ("holdout.csv", "terminal.csv", "matches.csv"):
        if M.sha256_file(data_dir / name) != manifest["files"][name]["sha256"]:
            problems.append(f"{name} does not match its manifest checksum")
    if problems:
        raise HoldoutCheckError("; ".join(problems))
    return {"dir": rel(data_dir), "manifest_sha256": recorded,
            "holdout_csv_sha256": manifest["files"]["holdout.csv"]["sha256"],
            "holdout_rows": manifest["files"]["holdout.csv"]["rows"]}


def check_champion(models_dir: Path) -> tuple[Bundle, dict]:
    """The current champion, loaded and validated by ipl_core, must be the exact file M4 evaluated on test."""
    bundle = load_champion(models_dir)
    meta = bundle.metadata
    tested = meta.get("historical_m4_results", {}).get("test_evaluated_model_sha256")
    problems = []
    if meta["model_sha256"] != tested:
        problems.append(f"champion {bundle.version} is not the model evaluated on the 2024-2025 test")
    if meta["training"]["seasons"] != [2008, 2022] or meta["split"]["test"] != [2024, 2025]:
        problems.append(f"champion {bundle.version} has unexpected training or test seasons")
    if problems:
        raise HoldoutCheckError("; ".join(problems))
    return bundle, {
        "version": bundle.version,
        "algorithm": bundle.algorithm,
        "config_id": meta["training"]["config_id"],
        "model_sha256": meta["model_sha256"],
        "training_seasons": meta["training"]["seasons"],
        "selected_on": meta["split"]["validation"],
        "tested_on": meta["split"]["test"],
        "champion_pointer": rel(models_dir / "champion.json"),
    }


# --------------------------------------------------------------------------------------------------
# Evaluation
# --------------------------------------------------------------------------------------------------

def bootstrap_mean(values: np.ndarray, resamples: int, seed: int) -> dict:
    """Match-level percentile bootstrap of a mean over matches (the resampling of modeling.paired_bootstrap)."""
    rng = np.random.default_rng(seed)
    means = values[rng.integers(0, len(values), size=(resamples, len(values)))].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return {"mean": float(values.mean()), "ci95": [float(lo), float(hi)]}


def bootstrap_difference(a: np.ndarray, b: np.ndarray, resamples: int, seed: int) -> dict:
    """mean(a) - mean(b) for two independent sets of matches, each resampled separately."""
    rng = np.random.default_rng(seed)
    ma = a[rng.integers(0, len(a), size=(resamples, len(a)))].mean(axis=1)
    mb = b[rng.integers(0, len(b), size=(resamples, len(b)))].mean(axis=1)
    lo, hi = np.percentile(ma - mb, [2.5, 97.5])
    return {"difference": float(a.mean() - b.mean()), "ci95": [float(lo), float(hi)]}


def predict(bundle: Bundle, df: pd.DataFrame) -> np.ndarray:
    """Probabilities through the runtime path (Bundle.predict_proba, which refuses terminal states), checked
    against the pipeline called directly the way M4 called it."""
    runtime = np.array(bundle.predict_proba(df[list(FEATURE_COLUMNS)].to_dict("records")))
    direct = M.predict(bundle.pipeline, df)
    if not np.array_equal(runtime, direct):
        raise HoldoutCheckError("Bundle.predict_proba and the pipeline disagree")
    return runtime


def evaluate(df: pd.DataFrame, bundle: Bundle, cfg: dict, train_venues: set[str], base_rate: float) -> tuple[dict, pd.DataFrame]:
    ev, seed = cfg["evaluation"], cfg["seed"]
    bins, resamples = ev["calibration_bins"], ev["bootstrap_resamples"]
    a = bundle.algorithm
    probs = {a: predict(bundle, df), "base_rate": np.full(len(df), base_rate)}
    per_match = {k: M.per_match_frame(df, p) for k, p in probs.items()}
    results = {
        "metrics": {k: M.metrics(df, p, bins) for k, p in probs.items()},
        "intervals": {m: bootstrap_mean(per_match[a][m].to_numpy(), resamples, seed) for m in INTERVAL_METRICS},
        "vs_base_rate": {m: M.paired_bootstrap(per_match[a], per_match["base_rate"], m, resamples, seed)
                         for m in ("log_loss", "brier")},
        "groups": {k: M.group_metrics(df, p, ev) for k, p in probs.items()},
        "venues": {k: M.venue_metrics(df, p, train_venues) for k, p in probs.items()},
        "per_match": per_match_records(df, probs[a], per_match[a]),
    }
    predictions = pd.DataFrame({"match_id": df["match_id"], "state_index": df["state_index"], "label": df["label"],
                                "p_champion": probs[a], "p_base_rate": probs["base_rate"]})
    return results, predictions


def per_match_records(df: pd.DataFrame, probs: np.ndarray, per_match: pd.DataFrame) -> list[dict]:
    frame = df.assign(p=probs)
    out = []
    for mid, rows in frame.groupby("match_id", sort=False):
        first, last = rows.iloc[0], rows.iloc[-1]
        m = per_match.loc[mid]
        out.append({"match_id": mid, "date": first["date"], "chasing_team": first["batting_team"],
                    "defending_team": first["bowling_team"], "venue": first["venue"], "target": int(first["target"]),
                    "chase_won": int(first["label"]), "states": int(m["n_states"]), "log_loss": float(m["log_loss"]),
                    "brier": float(m["brier"]), "accuracy": float(m["accuracy"]),
                    "p_first_state": float(first["p"]), "p_last_undecided_state": float(last["p"])})
    return out


def test_reference(m4_dir: Path, bundle: Bundle, cfg: dict) -> dict:
    """The M4 test results of the same model file, as recorded once in M4 (never re-evaluated). The per-match
    values come from M4's recorded predictions and must reproduce the recorded metrics."""
    meta = bundle.metadata
    path = m4_dir / "test_results.json"
    if not path.is_file():
        raise HoldoutCheckError(f"{rel(path)} not found: the M4 test record is needed for the comparison")
    if M.sha256_file(path) != meta["source"]["test_results_sha256"]:
        raise HoldoutCheckError(f"{rel(path)} is not the test record packaged with {bundle.version}")
    recorded = json.loads(path.read_text())
    a = bundle.algorithm
    preds = pd.read_csv(m4_dir / "test_predictions.csv", dtype={"match_id": str})
    bins = cfg["evaluation"]["calibration_bins"]
    for key, column in ((a, "p_selected"), ("base_rate", "p_base_rate")):
        again = M.metrics(preds, preds[column], bins)
        for view in ("match_weighted", "state_weighted"):
            for metric, value in again[view].items():
                if not math.isclose(value, recorded["metrics"][key][view][metric], rel_tol=0, abs_tol=FLOAT_TOLERANCE):
                    raise HoldoutCheckError(f"M4 test predictions do not reproduce the recorded {key} {view} {metric}")
    per_match = M.per_match_frame(preds, preds["p_selected"])
    first_states = preds[preds["state_index"] == 0]
    return {
        "record": rel(path),
        "record_sha256": meta["source"]["test_results_sha256"],
        "seasons": recorded["test_seasons"],
        "metrics": {k: recorded["metrics"][k] for k in (a, "base_rate")},
        "vs_base_rate": recorded["vs_base_rate"],
        "per_match": per_match,
        "first_state_accuracy": float(((first_states["p_selected"] >= 0.5) == (first_states["label"] == 1)).mean()),
        "first_state_matches": int(len(first_states)),
    }


def season_context(match_rows: list[dict]) -> dict:
    """Descriptive, match-level facts per split (usable matches only), from the M3 build."""
    out = {}
    for split in ("train", "validation", "test", HOLDOUT):
        rows = [r for r in match_rows if r["split"] == split and r["status"] == "usable"]
        targets = np.array([int(r["target"]) for r in rows])
        out[split] = {"matches": len(rows), "chase_won_share": float(np.mean([int(r["label"]) for r in rows])),
                      "mean_target": float(targets.mean()), "median_target": float(np.median(targets)),
                      "share_targets_200_plus": float((targets >= 200).mean())}
    return out


def read_csv_rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def run(*, data_dir: Path, models_dir: Path, m4_dir: Path, config_path: Path) -> tuple[dict, pd.DataFrame]:
    """Verify every input, then evaluate. Returns (the record, the state-level predictions)."""
    bundle, champion = check_champion(models_dir)
    season, snapshot = verify_snapshot()
    dataset = check_dataset(data_dir, bundle)
    match_rows = read_csv_rows(data_dir / "matches.csv")
    eligibility = check_eligibility(season, match_rows)
    usable = [season[mid] for mid in eligibility["usable_ids"]]
    df = M._read_split(data_dir, HOLDOUT)       # checksum-verified, non-terminal, labelled, hold-out rows only
    states = check_states(usable, df, read_csv_rows(data_dir / "terminal.csv"))

    cfg = yaml.safe_load(config_path.read_text())
    train_venues = set(bundle.pipeline.named_steps["preprocess"].named_transformers_["categorical"].categories_[2])
    base_rate = bundle.metadata["base_rate"]["p"]
    reference = test_reference(m4_dir, bundle, cfg)
    results, predictions = evaluate(df, bundle, cfg, train_venues, base_rate)

    a = bundle.algorithm
    ev = cfg["evaluation"]
    per_match = M.per_match_frame(df, predictions["p_champion"])
    test_pm = reference.pop("per_match")
    reference["intervals"] = {m: bootstrap_mean(test_pm[m].to_numpy(), ev["bootstrap_resamples"], cfg["seed"])
                              for m in INTERVAL_METRICS}
    reference["difference_holdout_minus_test"] = {
        m: bootstrap_difference(per_match[m].to_numpy(), test_pm[m].to_numpy(), ev["bootstrap_resamples"], cfg["seed"])
        for m in INTERVAL_METRICS}
    labels = df["label"].to_numpy()
    record = {
        "evaluation": "M8.2 one-time evaluation of the champion on the 2026 extra hold-out",
        "policy": ("Evaluated exactly once with the M4 champion; afterwards 2026 is the simulated-live demonstration "
                   "set, not an untouched hold-out (contract revision 8). Not used for training, tuning, selection "
                   "or the quality gate."),
        "evaluated_at": None,                  # set when written
        "champion": champion,
        "methodology": {
            "config": rel(config_path), "config_sha256": M.sha256_file(config_path),
            "metrics": "ipl_core.metrics.evaluate over non-terminal states (contract section 1 'Metrics')",
            "primary": "match-weighted log-loss", "accuracy_threshold": 0.5,
            "calibration_bins": ev["calibration_bins"], "bootstrap_resamples": ev["bootstrap_resamples"],
            "seed": cfg["seed"], "base_rate": base_rate,
            "prediction_path": "ipl_core.model.Bundle.predict_proba (identical to pipeline.predict_proba)",
        },
        "integrity": {"snapshot": snapshot, "dataset": dataset, "eligibility": {k: v for k, v in eligibility.items()
                                                                               if k != "usable_ids"},
                      "states": states},
        "counts": {
            "matches_in_season": eligibility["matches"], "matches_excluded": len(eligibility["excluded"]),
            "matches_evaluated": eligibility["usable"], "chase_won_matches": eligibility["chase_won_matches"],
            "chase_lost_matches": eligibility["chase_lost_matches"], "states_evaluated": int(len(df)),
            "terminal_states_not_scored": states["terminal_states"],
            "label_1_states": int(labels.sum()), "label_0_states": int(len(labels) - labels.sum()),
            "mean_states_per_match": float(len(df) / eligibility["usable"]),
        },
        **{k: results[k] for k in ("metrics", "intervals", "vs_base_rate", "groups", "venues")},
        "first_state_accuracy": float(np.mean([(r["p_first_state"] >= 0.5) == (r["chase_won"] == 1)
                                               for r in results["per_match"]])),
        "comparison": {"test_2024_2025": reference},
        "context": season_context(match_rows),
        "per_match": results["per_match"],
        "libraries": M.library_versions(),
    }
    return json.loads(json.dumps(record, default=float)), predictions


# --------------------------------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------------------------------

def ci(c: dict, fmt=R.f4) -> str:
    return f"[{fmt(c['ci95'][0])}, {fmt(c['ci95'][1])}]"


def signed(x: float, scale: float = 1.0, digits: int = 4, suffix: str = "") -> str:
    return f"{x * scale:+.{digits}f}{suffix}"


def write_report(record: dict, path: Path, figure: Path) -> None:
    ch = record["champion"]
    a = ch["algorithm"]
    name = NAMES[a]
    m, mt = record["metrics"], record["comparison"]["test_2024_2025"]
    t = mt["metrics"]
    c, integ, meth = record["counts"], record["integrity"], record["methodology"]
    ctx = record["context"]
    fig_rel = Path(rel(figure)).relative_to("ml/reports") if rel(figure).startswith("ml/reports") else figure
    out = [
        "# M8.2 hold-out report: 2026 season (evaluated once)",
        "",
        "Generated by `python ml/evaluate_holdout.py`; do not edit by hand. This is the single evaluation of the "
        "frozen champion on the 2026 extra hold-out, agreed before 2026 matches are used for the simulated-live "
        "demo. **After this evaluation 2026 is the simulated-live demonstration set, not an untouched hold-out** "
        "(contract revision 8, `contracts-rev8-text.md`). Nothing here was used to train, tune or select a model, "
        "and the bundle was not changed.",
        "",
        f"- Model: champion `{ch['version']}`: **{name}**, `{ch['config_id']}`, model file "
        f"`{ch['model_sha256'][:23]}…`. The same file was selected on {ch['selected_on'][0]} validation and "
        f"evaluated once on {ch['tested_on'][0]}–{ch['tested_on'][1]} test in M4 "
        f"(`m4-test-report.md`). Trained on {ch['training_seasons'][0]}–{ch['training_seasons'][1]} only.",
        f"- Evaluated: {record['evaluated_at']}. Record: `m8-holdout-results.json` (tracked; its presence makes "
        "the script refuse a second evaluation).",
        "",
        "## Dataset integrity",
        "",
        R.table(["Check", "Result"], [
            ["Snapshot archive vs `data/manifest.yaml`", f"pass: `{integ['snapshot']['archive_sha256'][:23]}…`"],
            ["Archive contents vs manifest", f"pass: {integ['snapshot']['json_files']:,} JSON files, "
                                             f"`{integ['snapshot']['contents_sha256'][:23]}…`"],
            ["Extracted 2026 files vs archive", f"pass: {integ['snapshot']['extracted_2026_files_identical']} "
                                                "files byte-identical"],
            ["M3 build is the one recorded in the bundle", f"pass: manifest `{integ['dataset']['manifest_sha256'][:23]}…`"],
            ["`holdout.csv` vs build manifest", f"pass: {integ['dataset']['holdout_rows']:,} rows, "
                                                f"`{integ['dataset']['holdout_csv_sha256'][:23]}…`"],
            ["Eligibility: ipl_core vs M3 build vs agreed counts", f"pass: {c['matches_in_season']} matches, "
                                                                   f"{c['matches_evaluated']} usable, "
                                                                   f"{c['matches_excluded']} excluded"],
            ["Every hold-out state recomputed with `ipl_core.states`", f"pass: {integ['states']['states']:,} states "
                                                                        f"and {integ['states']['terminal_states']} "
                                                                        "terminal states identical"],
            ["Champion is the M4-tested model file", f"pass: `{ch['model_sha256'][:23]}…`"],
            ["M4 test record for the comparison", f"pass: `{mt['record_sha256'][:23]}…`, reproduced from M4's "
                                                  "recorded predictions"],
        ]),
        "",
        "## Matches and states",
        "",
        "Matches and states are different units. Each evaluated match contributes one row per non-terminal chase "
        "state (state 0 before the first ball, then one after every delivery, wides and no-balls included), so "
        "states within a match are strongly correlated; the match is the independent unit.",
        "",
        R.table(["Unit", "Count"], [
            [f"Matches in the {record['integrity']['eligibility']['season']} season", c["matches_in_season"]],
            ["Matches excluded (contract exclusion rules, unchanged)", c["matches_excluded"]],
            ["**Matches evaluated**", f"**{c['matches_evaluated']}** ({c['chase_won_matches']} chases won, "
                                      f"{c['chase_lost_matches']} lost)"],
            ["**States evaluated** (non-terminal)", f"**{c['states_evaluated']:,}** (label 1: {c['label_1_states']:,}; "
                                                    f"label 0: {c['label_0_states']:,})"],
            ["States per match (mean)", f"{c['mean_states_per_match']:.2f}"],
            ["Terminal states (decided, never scored)", c["terminal_states_not_scored"]],
        ]),
        "",
        "Excluded matches (every matching reason; the first is the primary reason):",
        "",
        R.table(["Match", "Date", "Reasons"], [[e["match_id"], e["date"], ", ".join(e["reasons"])]
                                               for e in integ["eligibility"]["excluded"]]),
        "",
        "## Methodology",
        "",
        f"- Same procedure as the M4 test evaluation, from `{meth['config']}` (read only): metrics from "
        "`ipl_core.metrics` over non-terminal states; **match-weighted** (each match counts equally; primary) and "
        f"**state-weighted** (pooled); accuracy at threshold {meth['accuracy_threshold']}; "
        f"{meth['calibration_bins']} equal-width calibration bins and ECE in both weightings.",
        "- Rows: the M3 `holdout.csv` (checksum-verified, recomputed above), features exactly `FEATURE_COLUMNS`.",
        "- Predictions through `ipl_core.model.Bundle.predict_proba`, the backend's inference path; identical to "
        "calling the scikit-learn pipeline directly.",
        f"- Reference predictor: the training base rate p = {meth['base_rate']:.4f} (chase wins in 2008–2022 "
        "training matches), as in M4.",
        f"- Uncertainty: match-level percentile bootstrap, {meth['bootstrap_resamples']:,} resamples, seed "
        f"{meth['seed']}. Paired against the base rate on the same matches; unpaired (each set resampled "
        "separately) for 2026 against 2024–2025, which are different matches.",
        "",
        "## Results (2026)",
        "",
        R.table(R.metric_header(True), R.metric_rows([(name, m[a]), ("Base rate", m["base_rate"])], m["base_rate"])),
        "",
        "Match-weighted metrics with 95% bootstrap intervals:",
        "",
        R.table(["Metric", "2026", "95% interval"],
                [[LABELS[k], R.f4(v["mean"]) if k != "accuracy" else R.pct(v["mean"]),
                  ci(v) if k != "accuracy" else ci(v, R.pct)] for k, v in record["intervals"].items()]),
        "",
        "Paired match-level bootstrap, champion minus base rate (negative favours the model):",
        "",
        R.table(["Metric", "Mean difference", "95% interval"],
                [[f"MW {LABELS[k]}", f"{v['difference']:+.4f}", f"[{v['ci95'][0]:+.4f}, {v['ci95'][1]:+.4f}]"]
                 for k, v in record["vs_base_rate"].items()]),
        "",
        "## Comparison with the 2024–2025 test evaluation",
        "",
        "The 2024–2025 numbers are M4's one-time test results for the same model file (recorded, not "
        "re-evaluated). Differences are 2026 minus test; for log-loss and Brier a positive difference means 2026 "
        "is worse.",
        "",
    ]
    rows = []
    for metric in INTERVAL_METRICS:
        fmt = R.pct if metric == "accuracy" else R.f4
        d = mt["difference_holdout_minus_test"][metric]
        scale, suffix, digits = (100, " pp", 1) if metric == "accuracy" else (1, "", 4)
        rows.append([f"MW {LABELS[metric]}", f"{fmt(record['intervals'][metric]['mean'])} {ci(record['intervals'][metric], fmt)}",
                     f"{fmt(mt['intervals'][metric]['mean'])} {ci(mt['intervals'][metric], fmt)}",
                     f"{signed(d['difference'], scale, digits, suffix)} "
                     f"[{signed(d['ci95'][0], scale, digits, suffix)}, {signed(d['ci95'][1], scale, digits, suffix)}]"])
    for metric in INTERVAL_METRICS:
        fmt = R.pct if metric == "accuracy" else R.f4
        rows.append([f"SW {LABELS[metric]}", fmt(m[a]["state_weighted"][metric]),
                     fmt(t[a]["state_weighted"][metric]), "–"])
    for view in ("state_weighted", "match_weighted"):
        rows.append([f"ECE ({'states' if view == 'state_weighted' else 'matches'})", R.f4(m[a]["ece"][view]),
                     R.f4(t[a]["ece"][view]), "–"])
    rows.append(["Base rate MW log-loss", R.f4(m["base_rate"]["match_weighted"]["log_loss"]),
                 R.f4(t["base_rate"]["match_weighted"]["log_loss"]), "–"])
    rows.append(["MW log-loss improvement over base rate",
                 R.improvement(m[a]["match_weighted"]["log_loss"], m["base_rate"]["match_weighted"]["log_loss"]),
                 R.improvement(t[a]["match_weighted"]["log_loss"], t["base_rate"]["match_weighted"]["log_loss"]), "–"])
    rows.append(["Pre-chase prediction (state 0) on the right side of 50%",
                 f"{R.pct(record['first_state_accuracy'])} of {c['matches_evaluated']}",
                 f"{R.pct(mt['first_state_accuracy'])} of {mt['first_state_matches']}", "–"])
    rows.append(["Matches / states", f"{m[a]['n_matches']} / {m[a]['n_states']:,}",
                 f"{t[a]['n_matches']} / {t[a]['n_states']:,}", "–"])
    out += [R.table(["Metric", "2026 (95% interval)", "2024–2025 test (95% interval)", "Difference (95% interval)"], rows),
            "",
            "Season context (usable matches, from the M3 build; descriptive only):",
            "",
            R.table(["Split", "Matches", "Chase won", "Mean target", "Median target", "Targets ≥ 200"],
                    [[s, v["matches"], R.pct(v["chase_won_share"]), f"{v['mean_target']:.1f}",
                      f"{v['median_target']:.0f}", R.pct(v["share_targets_200_plus"])]
                     for s, v in ctx.items()]),
            "",
            "## Calibration",
            "",
            f"![2026 and 2024–2025 reliability]({fig_rel})",
            "",
            f"State-weighted bins of the champion (ECE {R.f4(m[a]['ece']['state_weighted'])} on 2026, "
            f"{R.f4(t[a]['ece']['state_weighted'])} on 2024–2025 test):",
            ""]
    header, crow = R.calibration_rows([("2026", m[a]["calibration"]), ("Test", t[a]["calibration"])])
    out += [R.table(header, crow), "",
            "## Venues not represented in training (2026)", "",
            "Unseen = absent from every training row (the one-hot encoder's training categories); the model then "
            "uses no venue term. Few matches per venue: indicative only.", ""]
    header, vrows = R.venue_rows([(name, record["venues"][a]), ("Base rate", record["venues"]["base_rate"])])
    out += [R.table(header, vrows), "", "## Match-state groups (2026, state-weighted within each group)", ""]
    titles = {"stage": "Chase stage (legal balls bowled)", "wickets_remaining": "Wickets remaining",
              "required_run_rate": "Required run rate"}
    for family, title in titles.items():
        header, grows = R.group_rows([(name, record["groups"][a])], family)
        out += [f"### {title}", "", R.table(header, grows), ""]
    lim = limitations(record)
    out += ["## Limitations and interpretation", ""] + [f"- {x}" for x in lim] + [""]
    path.write_text("\n".join(out), encoding="utf-8")


def limitations(record: dict) -> list[str]:
    a = record["champion"]["algorithm"]
    m, t = record["metrics"], record["comparison"]["test_2024_2025"]["metrics"]
    ctx, c = record["context"], record["counts"]
    d = record["comparison"]["test_2024_2025"]["difference_holdout_minus_test"]["log_loss"]
    overlaps = d["ci95"][0] <= 0 <= d["ci95"][1]
    return [
        f"**Small sample.** {c['matches_evaluated']} matches; the {c['states_evaluated']:,} states are not "
        "independent. The bootstrap intervals above are the honest precision: "
        + ("the 95% interval for the 2026 − test difference in match-weighted log-loss includes zero, so the "
           "two evaluations are not distinguishable at this sample size." if overlaps else
           "the 95% interval for the 2026 − test difference in match-weighted log-loss excludes zero."),
        f"**Different outcome mix.** Chasing teams won {R.pct(ctx[HOLDOUT]['chase_won_share'])} of usable 2026 "
        f"matches, against {R.pct(ctx['train']['chase_won_share'])} in training and "
        f"{R.pct(ctx['test']['chase_won_share'])} in test. The base-rate reference is fixed at the training "
        "rate, so its score, and the model's improvement over it, depend on how far each season's chase win "
        "share is from that rate; compare improvements across seasons with care.",
        f"**Scoring era.** Mean usable target {ctx[HOLDOUT]['mean_target']:.1f} in 2026 versus "
        f"{ctx['train']['mean_target']:.1f} in training (2008–2022) and {ctx['test']['mean_target']:.1f} in test. "
        "The model has no feature for era or rule changes beyond the numeric `season`, which for 2026 lies "
        "further outside the training range than the test seasons did.",
        calibration_note(record),
        "**Unseen venues.** Venues absent from training get no venue effect (one-hot `handle_unknown=ignore`); "
        "see the venue table.",
        "**Coverage.** Ties, no-results, DLS and reduced-overs matches are excluded by the contract, so these "
        "metrics say nothing about them. State-weighted metrics weight long chases more; match-weighted is the "
        "primary view.",
        f"**Not a selection signal.** The champion was fixed before this run and is unchanged. These results must "
        "not be used to tune or choose a model; any model developed after this point cannot use 2026 as "
        "independent evidence, because 2026 has now been seen and becomes the simulated-live demo set.",
        "**Not a quality gate.** The contract's gate uses the frozen 2023 validation set; this is a one-off "
        f"report. Champion MW log-loss here: {R.f4(m[a]['match_weighted']['log_loss'])} (test: "
        f"{R.f4(t[a]['match_weighted']['log_loss'])}).",
    ]


# --------------------------------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------------------------------

def calibration_note(record: dict) -> str:
    a = record["champion"]["algorithm"]
    bins = [b for b in record["metrics"][a]["calibration"] if b["count"]]
    gaps = [(b["observed"] - b["mean_predicted"], b["bin"]) for b in bins]
    n = sum(b["count"] for b in bins)
    predicted = sum(b["count"] * b["mean_predicted"] for b in bins) / n
    observed = sum(b["count"] * b["observed"] for b in bins) / n
    largest = max(gaps, key=lambda g: abs(g[0]))
    side = "understates" if observed > predicted else "overstates"
    test_ece = record["comparison"]["test_2024_2025"]["metrics"][a]["ece"]["state_weighted"]
    return (f"**Calibration shift.** State-weighted ECE is {R.f4(record['metrics'][a]['ece']['state_weighted'])} on "
            f"2026 against {R.f4(test_ece)} on test. Over all 2026 states the mean prediction is "
            f"{R.pct(predicted)} and the observed chase win rate {R.pct(observed)}: in 2026 the model {side} the "
            f"chasing side's chances. The gap (observed − predicted) ranges from {min(gaps)[0]:+.2f} to "
            f"{max(gaps)[0]:+.2f} across bins and is largest in the {largest[1]} bin ({largest[0]:+.2f}). Log-loss, "
            "Brier and accuracy stay close to test, so the ordering of match situations holds better than the "
            "probability levels. The simulated-live demo shows these same probabilities.")


def comparable(record: dict) -> dict:
    return {k: v for k, v in record.items() if k not in VOLATILE}


def write_outputs(record: dict) -> None:
    """The figure and the report, from a record alone."""
    a = record["champion"]["algorithm"]
    FIGURE_PATH.parent.mkdir(parents=True, exist_ok=True)
    R.reliability_plot(FIGURE_PATH, "Champion reliability: 2026 hold-out and 2024–2025 test",
                       [("2026 hold-out", record["metrics"][a]["calibration"]),
                        ("2024–2025 test", record["comparison"]["test_2024_2025"]["metrics"][a]["calibration"])],
                       record["methodology"]["base_rate"], direct_labels=False)
    write_report(record, REPORT_PATH, FIGURE_PATH)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--reproduce", action="store_true",
                      help="recompute and compare with the recorded results; writes nothing")
    mode.add_argument("--write-report", action="store_true",
                      help="rewrite the report and figure from the recorded results; no data is read")
    args = parser.parse_args(argv)
    if args.write_report:
        if not RECORD_PATH.exists():
            raise SystemExit("no recorded results: the 2026 hold-out has not been evaluated")
        write_outputs(json.loads(RECORD_PATH.read_text()))
        print(f"rewrote {rel(REPORT_PATH)} and {rel(FIGURE_PATH)} from {rel(RECORD_PATH)}")
        return 0
    # The guard comes first, before any data is read.
    if RECORD_PATH.exists() and not args.reproduce:
        raise SystemExit(f"{rel(RECORD_PATH)} exists: the 2026 hold-out has already been evaluated once. "
                         "Use --reproduce to confirm the recorded numbers; a second evaluation is not allowed.")
    if args.reproduce and not RECORD_PATH.exists():
        raise SystemExit("nothing to reproduce: the 2026 hold-out has not been evaluated")

    try:
        record, predictions = run(data_dir=DATA_DIR, models_dir=MODELS_DIR, m4_dir=M4_DIR, config_path=CONFIG_PATH)
    except HoldoutCheckError as exc:
        raise SystemExit(f"refusing to evaluate: {exc}") from exc

    if args.reproduce:
        recorded = json.loads(RECORD_PATH.read_text())
        same = json.dumps(comparable(record), sort_keys=True) == json.dumps(comparable(recorded), sort_keys=True)
        print("reproduced: identical hold-out results" if same else "NOT reproduced: hold-out results differ")
        return 0 if same else 1

    record["evaluated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    predictions.to_csv(OUTPUT_DIR / "holdout_predictions.csv", index=False)
    write_outputs(record)
    RECORD_PATH.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")   # last: marks the run done
    a = record["champion"]["algorithm"]
    mw = record["metrics"][a]["match_weighted"]
    print(f"2026 hold-out (evaluated once): {NAMES[a]} MW log-loss {mw['log_loss']:.4f}, MW Brier {mw['brier']:.4f}, "
          f"MW accuracy {100 * mw['accuracy']:.1f}%; report {rel(REPORT_PATH)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
