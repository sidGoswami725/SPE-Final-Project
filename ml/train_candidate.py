"""Train one candidate model bundle from a fixed configuration (MLOps quality gate workflow).

Usage (from the repository root, after `python ml/build_datasets.py`):

    python ml/train_candidate.py [--config ml/configs/candidate-lr.yaml]                # 2008-2022 (the champion's)
    python ml/train_candidate.py --config ml/configs/candidate-lr-2008-2023.yaml        # between-season retrain (A11)
    python ml/train_candidate.py --compare-with models/20261205-lr-3c091d5c8cc8   # reproducibility check

Steps:
1. Load the rows of the configured training window `training_seasons: [first, last]` (docs/contracts.md
   amendment A11). Seasons may come from the training split (2008-2022) and the validation split (2023) only:
   the test seasons (2024-2025) and the 2026 hold-out are never training data. Manifest checksums, split and
   labels are verified by modeling.load_split, which also refuses the 2026 hold-out. Check that the window's
   first and last seasons have rows, that the window ends before the first season of the configured frozen
   evaluation set, and that no match of that set is among the training rows.
2. Fit the configured Logistic Regression Pipeline (the M4 code: modeling.logistic_regression / fit).
3. Determinism: fit a second, independent time, and reload the saved file; both must give identical
   predictions on every training row. Byte-identical model files are not required.
4. Write the bundle (model.joblib, metadata.json) to a temporary directory under the staging area
   (ml/outputs/candidates/, gitignored), check it with load_bundle(), then rename it to <version>/.
   A failure at any step leaves no bundle. Nothing under models/ is touched: promotion is ml/promote.py.

--compare-with checks that a freshly trained candidate reproduces an existing bundle: same configuration,
same training-data provenance, identical predictions on the frozen evaluation set, and the bundle's recorded
2023 metrics. Exit code 0 if everything matches, 1 otherwise.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import yaml

import modeling as M
import quality_gate as G
from ipl_core import FEATURE_COLUMNS, FEATURE_VERSION
from ipl_core.model import BUNDLE_FORMAT, METADATA_FILE, MODEL_FILE, load_bundle
from ipl_core.splits import SPLIT_SEASONS, TEST, TRAIN, VALIDATION, split_for_season
from snapshot import REPO_ROOT

DEFAULT_CONFIG = REPO_ROOT / "ml" / "configs" / "candidate-lr.yaml"
REQUIRED_LIBRARIES = ("numpy", "pandas", "scikit-learn", "joblib")   # as ml/package_bundle.py
ALGORITHM_CODES = {"logistic_regression": "lr"}
TRAINABLE_SPLITS = (TRAIN, VALIDATION)   # in chronological order; test and hold-out seasons are never trained on


class TrainingError(Exception):
    """The candidate cannot be trained safely; no bundle is written."""


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def resolve(path: str | Path, root: Path) -> Path:
    path = Path(path)
    return path if path.is_absolute() else root / path


def load_config(path: Path) -> dict:
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    try:
        model = cfg["model"]
        if "training_split" in cfg:
            raise TrainingError("training_split is replaced by training_seasons: [first, last] "
                                "(docs/contracts.md amendment A11)")
        cfg["training_seasons"] = training_window(cfg["training_seasons"])
        if model["algorithm"] not in ALGORITHM_CODES:
            raise TrainingError(f"algorithm {model['algorithm']!r} is not supported (the runtime image serves "
                                "Logistic Regression bundles only)")
        if model["weighting"] not in (M.STATE, M.MATCH_BALANCED):
            raise TrainingError(f"unknown weighting {model['weighting']!r}")
        for key in ("scaler", "C", "quantiles", "max_iter"):
            model[key]
        for key in ("name", "seed", "data_dir", "output_dir", "eval_set"):
            cfg[key]
    except KeyError as exc:
        raise TrainingError(f"{path} is missing {exc}") from None
    return cfg


def training_window(value) -> tuple[int, int]:
    """The configured window [first, last] (inclusive), checked: whole seasons of the trainable splits only."""
    if (not isinstance(value, (list, tuple)) or len(value) != 2
            or not all(isinstance(v, int) and not isinstance(v, bool) for v in value)):
        raise TrainingError(f"training_seasons must be [first, last] (two season years), got {value!r}")
    first, last = value
    if first > last:
        raise TrainingError(f"training_seasons {value}: the first season is after the last")
    for season in range(first, last + 1):
        try:
            split = split_for_season(season)
        except ValueError as exc:
            raise TrainingError(f"training_seasons {value}: {exc}") from None
        if split not in TRAINABLE_SPLITS:
            raise TrainingError(f"training_seasons {value} includes {season} ({split} split); only the "
                                f"{' and '.join(TRAINABLE_SPLITS)} splits ({SPLIT_SEASONS[TRAIN][0]}-"
                                f"{SPLIT_SEASONS[VALIDATION][1]}) can be training data: the test seasons and the "
                                "2026 hold-out are never training data")
    return first, last


def eval_set_manifest(eval_set: Path) -> dict:
    """The frozen evaluation set's manifest: its name, seasons and files (the leakage checks need all three)."""
    path = eval_set / G.MANIFEST_FILE
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["files"], manifest["seasons"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise TrainingError(f"{path} must list the frozen set's files and seasons: {exc!r}") from None
    return manifest


def load_training(cfg: dict, root: Path) -> tuple[pd.DataFrame, dict]:
    """The rows of the configured training window and their provenance, after the leakage checks."""
    first, last = cfg["training_seasons"]
    eval_dir = resolve(cfg["eval_set"], root)
    eval_manifest = eval_set_manifest(eval_dir)
    eval_seasons = [int(s) for s in eval_manifest["seasons"]]
    if not eval_seasons or last >= min(eval_seasons):
        raise TrainingError(f"training_seasons [{first}, {last}] reach the seasons of the frozen evaluation set "
                            f"{eval_dir.name} {eval_seasons}; the gate would score the candidate on its own "
                            "training matches (or on matches older than some it trained on). Refusing to train")
    data_dir = resolve(cfg["data_dir"], root)
    splits = [s for s in TRAINABLE_SPLITS if any(split_for_season(y) == s for y in range(first, last + 1))]
    frames = [M.load_split(data_dir, split) for split in splits]
    rows = frames[0] if len(frames) == 1 else pd.concat(frames, ignore_index=True)
    in_window = rows["season"].between(first, last)
    if not in_window.all():
        rows = rows.loc[in_window].reset_index(drop=True)
    seasons = sorted(int(s) for s in rows["season"].unique())
    if not seasons or seasons[0] != first or seasons[-1] != last:
        raise TrainingError(f"training_seasons [{first}, {last}]: the data has rows for {seasons} only; the "
                            "window's first and last seasons must both be present")
    if any(split_for_season(s) not in TRAINABLE_SPLITS for s in seasons):
        raise TrainingError(f"training rows include seasons outside the trainable splits: {seasons}")
    overlap = sorted({Path(name).stem for name in eval_manifest["files"]} & set(rows["match_id"]))
    if overlap:
        raise TrainingError(f"{len(overlap)} matches of the frozen evaluation set are in the training rows "
                            f"(e.g. {overlap[:3]}); refusing to train")
    manifest_path = data_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    ids = "".join(f"{m}\n" for m in sorted(rows["match_id"].unique()))
    provenance = {
        "source": manifest["source"]["dataset"],
        "checksum": manifest["source"]["archive_checksum"],
        "states_manifest_sha256": sha256_bytes(manifest_path.read_bytes()),
        "train_csv_sha256": manifest["files"]["train.csv"]["sha256"],
        "split_files_sha256": {f"{s}.csv": manifest["files"][f"{s}.csv"]["sha256"] for s in splits},
        "training_match_ids_sha256": sha256_bytes(ids.encode()),
        "eval_set": eval_manifest.get("eval_set", eval_dir.name),
        "eval_set_seasons": eval_seasons,
        "eval_set_overlap": 0,
    }
    return rows, {"seasons": [seasons[0], seasons[-1]], "splits": splits, **provenance}


def fit(cfg: dict, train: pd.DataFrame):
    m = cfg["model"]
    pipe = M.logistic_regression(m["C"], m["scaler"], cfg["seed"], m["quantiles"], m["max_iter"])
    return M.fit(pipe, train, M.training_weights(train, m["weighting"]))


def git_state(root: Path) -> tuple[str | None, bool | None]:
    """(HEAD commit, whether tracked or untracked files differ from it); (None, None) outside Git."""
    try:
        head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
        status = subprocess.run(["git", "-C", str(root), "status", "--porcelain"], capture_output=True, text=True,
                                check=True).stdout
        return head, bool(status.strip())
    except (OSError, subprocess.CalledProcessError):
        return None, None


def build_metadata(cfg: dict, config_path: Path, train: pd.DataFrame, provenance: dict, model_sha: str,
                   now: datetime, root: Path) -> dict:
    m = cfg["model"]
    p, wins, n = M.base_rate_from_training(train)
    commit, dirty = git_state(root)
    seasons, splits = provenance.pop("seasons"), provenance.pop("splits")
    return {
        "bundle_format": BUNDLE_FORMAT,
        "version": f"{now:%Y%m%d}-{ALGORITHM_CODES[m['algorithm']]}-{model_sha[7:19]}",
        "algorithm": m["algorithm"],
        "model_file": MODEL_FILE,
        "model_sha256": model_sha,
        "feature_version": FEATURE_VERSION,
        "feature_columns": list(FEATURE_COLUMNS),
        "output": "P(chasing team wins) = predict_proba(...)[:, 1]; model classes [0, 1]",
        "training": {
            "seasons": seasons,
            "window": list(cfg["training_seasons"]),
            "split": "+".join(splits),
            "matches": int(train["match_id"].nunique()),
            "states": int(len(train)),
            "trained_on": f"{now:%Y-%m-%d}",
            "trained_at": now.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "experiment": "candidate",
            "config": cfg["name"],
            "config_file": str(config_path.relative_to(root)) if config_path.is_relative_to(root) else str(config_path),
            "config_sha256": sha256_bytes(config_path.read_bytes()),
            "params": {"scaler": m["scaler"], "C": m["C"]},
            "weighting": m["weighting"],
            "max_iter": m["max_iter"],
            "seed": cfg["seed"],
        },
        "base_rate": {"p": p, "chase_wins": wins, "training_matches": n},
        "split": {"train_until": seasons[1],
                  "gate_eval_set": {"name": provenance["eval_set"], "seasons": provenance["eval_set_seasons"]},
                  "contract_splits": {name: list(SPLIT_SEASONS[name]) for name in (TRAIN, VALIDATION, TEST)}},
        "dataset": provenance,
        "libraries": {"required": {name: M.library_versions()[name] for name in REQUIRED_LIBRARIES},
                      "training_environment": M.library_versions()},
        "reproducibility": {"training_commit": commit, "code_dirty": dirty,
                            "refit_predictions_identical": True, "reload_predictions_identical": True},
        "evidence": {"independent_test": None,
                     "note": (f"Trained on {seasons[0]}-{seasons[1]}. No independent test result: the quality gate "
                              f"compares it with the champion on the frozen {provenance['eval_set']} regression set "
                              f"(seasons {provenance['eval_set_seasons']}), which is not independent evaluation "
                              "evidence. It was never evaluated on 2026.")},
    }


def train_candidate(config_path: Path = DEFAULT_CONFIG, root: Path = REPO_ROOT, output_dir: Path | None = None,
                    now: datetime | None = None) -> Path:
    """Train, verify and stage one candidate bundle; return its directory."""
    cfg = load_config(config_path)
    out = output_dir or resolve(cfg["output_dir"], root)
    train, provenance = load_training(cfg, root)
    pipe, again = fit(cfg, train), fit(cfg, train)
    probs = M.predict(pipe, train)
    if not np.array_equal(probs, M.predict(again, train)):
        raise TrainingError("two fits of the same configuration on the same rows predict differently; "
                            "training is not deterministic, refusing to stage the candidate")
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".candidate-", dir=out))
    try:
        joblib.dump(pipe, tmp / MODEL_FILE)
        if not np.array_equal(probs, M.predict(joblib.load(tmp / MODEL_FILE), train)):
            raise TrainingError("the saved model does not reproduce the fitted model's predictions")
        model_sha = sha256_bytes((tmp / MODEL_FILE).read_bytes())
        metadata = build_metadata(cfg, config_path, train, provenance, model_sha,
                                  now or datetime.now(timezone.utc), root)
        (tmp / METADATA_FILE).write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        load_bundle(tmp)              # every load-time check, before the bundle becomes visible
        target = out / metadata["version"]
        if target.exists():
            raise TrainingError(f"{target} already exists; staged bundles are never overwritten")
        os.chmod(tmp, 0o755)
        os.rename(tmp, target)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
    return target


# --------------------------------------------------------------------------------------------------
# Reproducibility check
# --------------------------------------------------------------------------------------------------

def compare_with(candidate_dir: Path, reference_dir: Path, eval_set: G.EvalSet) -> dict:
    """Does the candidate reproduce the reference bundle? Configuration, provenance, predictions, metrics."""
    cand, ref = load_bundle(candidate_dir), load_bundle(reference_dir)
    ct, rt = cand.metadata["training"], ref.metadata["training"]
    cd, rd = cand.metadata["dataset"], ref.metadata["dataset"]
    p_c, p_r = G.predict(cand, eval_set.rows), G.predict(ref, eval_set.rows)
    mc = G.metric_summary(eval_set.rows, p_c)["match_weighted"]
    recorded = ref.metadata.get("historical_m4_results", {}).get("validation_2023", {}).get("match_weighted")
    recorded = recorded or G.metric_summary(eval_set.rows, p_r)["match_weighted"]
    max_diff = float(np.max(np.abs(p_c - p_r)))
    checks = {
        "configuration": {"ok": (ct["params"], ct["weighting"], ct["seed"]) == (rt["params"], rt["weighting"], rt["seed"]),
                          "candidate": [ct["params"], ct["weighting"], ct["seed"]],
                          "reference": [rt["params"], rt["weighting"], rt["seed"]]},
        "training_data": {"ok": (cd["checksum"], cd["states_manifest_sha256"], ct["seasons"], ct["matches"], ct["states"])
                          == (rd["checksum"], rd["states_manifest_sha256"], rt["seasons"], rt["matches"], rt["states"]),
                          "candidate": [cd["checksum"], cd["states_manifest_sha256"], ct["seasons"], ct["matches"], ct["states"]],
                          "reference": [rd["checksum"], rd["states_manifest_sha256"], rt["seasons"], rt["matches"], rt["states"]]},
        "base_rate": {"ok": cand.metadata["base_rate"] == ref.metadata["base_rate"]},
        "predictions": {"ok": max_diff <= G.EQUIVALENCE_TOLERANCE, "max_abs_difference": max_diff,
                        "states": int(len(eval_set.rows))},
        "metrics_2023": {"ok": all(abs(mc[k] - recorded[k]) <= G.EQUIVALENCE_TOLERANCE for k in ("log_loss", "brier", "accuracy")),
                         "candidate": {k: mc[k] for k in ("log_loss", "brier", "accuracy")},
                         "reference_recorded": {k: recorded[k] for k in ("log_loss", "brier", "accuracy")}},
        "model_file_identical (information only)": {
            "ok": cand.metadata["model_sha256"] == ref.metadata["model_sha256"],
            "candidate": cand.metadata["model_sha256"], "reference": ref.metadata["model_sha256"]},
    }
    decisive = [v["ok"] for k, v in checks.items() if "information only" not in k]
    return {"candidate": cand.version, "reference": ref.version, "reproduces": all(decisive), "checks": checks}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-dir", type=Path, help="staging directory (default: the config's output_dir)")
    parser.add_argument("--compare-with", type=Path, metavar="BUNDLE",
                        help="after training, check that the candidate reproduces this bundle")
    args = parser.parse_args(argv)
    try:
        target = train_candidate(args.config.resolve(), output_dir=args.output_dir)
    except TrainingError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    meta = json.loads((target / METADATA_FILE).read_text())
    print(f"staged candidate {target} ({meta['model_sha256']}); trained on {meta['training']['matches']} matches "
          f"{meta['training']['seasons']}; commit {meta['reproducibility']['training_commit']}"
          f"{' (uncommitted changes: dry runs only)' if meta['reproducibility']['code_dirty'] else ''}")
    print(f"next: python ml/promote.py {target} [--dry-run]")
    if args.compare_with:
        result = compare_with(target, args.compare_with, G.load_eval_set())
        print(json.dumps(result, indent=2))
        print("REPRODUCES" if result["reproduces"] else "DOES NOT REPRODUCE", result["reference"])
        return 0 if result["reproduces"] else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
