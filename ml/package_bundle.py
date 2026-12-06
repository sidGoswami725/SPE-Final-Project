"""Package the frozen M4 Logistic Regression model as a versioned bundle under models/.

Usage (from the repository root):

    python ml/package_bundle.py                  # create models/<version>/ from ml/outputs/m4/
    python ml/package_bundle.py --set-champion   # ... and point models/champion.json at it

The model is **not** retrained: model.joblib is a byte copy of ml/outputs/m4/models/logistic_regression.joblib.
Packaging stops if the source or the copy does not have the expected SHA-256, and never overwrites an
existing bundle. ml/outputs/m4/ is only read. Metadata carries the recorded M4 validation and test
results, copied (never recomputed) and labelled as historical M4 results.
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

from ipl_core import FEATURE_COLUMNS, FEATURE_VERSION
from ipl_core.model import BUNDLE_FORMAT, CHAMPION_FILE, METADATA_FILE, MODEL_FILE, load_bundle

REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = REPO_ROOT / "ml" / "outputs" / "m4"
MODELS_DIR = REPO_ROOT / "models"
EXPECTED_SHA256 = "sha256:3c091d5c8cc8a1011044a0815f3f0f4ca5e4d193a59c340567165cf15b59576a"
REQUIRED_LIBRARIES = ("numpy", "pandas", "scikit-learn", "joblib")   # needed to unpickle the model and build its input
ALGORITHM_CODES = {"logistic_regression": "lr", "xgboost": "xgb"}


def sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def git_head() -> str | None:
    try:
        return subprocess.run(["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def trained_on(source: Path) -> str:
    """Date of the M4 training run, from the first timestamp in its train.log (YYYY-MM-DD)."""
    first = (source / "train.log").read_text(encoding="utf-8").split(" ", 1)[0]
    datetime.strptime(first, "%Y-%m-%d")
    return first


def build_metadata(source: Path, expected_sha: str) -> dict:
    selection = json.loads((source / "selection.json").read_text())
    validation = json.loads((source / "validation_results.json").read_text())
    test = json.loads((source / "test_results.json").read_text())
    sel = selection["selected"]
    algorithm = sel["algorithm"]
    if sel["model"]["sha256"] != expected_sha:
        raise SystemExit(f"selection.json records {sel['model']['sha256']}, expected {expected_sha}; stopping")
    if test["selected"]["model"]["sha256"] != expected_sha:
        raise SystemExit("test_results.json was not produced by the expected model; stopping")
    if selection["feature_version"] != FEATURE_VERSION or selection["feature_columns"] != list(FEATURE_COLUMNS):
        raise SystemExit("the M4 model was trained for different features than this ipl_core; stopping")

    date = trained_on(source)
    version = f"{date.replace('-', '')}-{ALGORITHM_CODES[algorithm]}-{expected_sha[7:19]}"
    train = validation["train"][algorithm]
    keep = ("match_weighted", "state_weighted", "ece", "n_matches", "n_states", "calibration")
    return {
        "bundle_format": BUNDLE_FORMAT,
        "version": version,
        "algorithm": algorithm,
        "model_file": MODEL_FILE,
        "model_sha256": expected_sha,
        "feature_version": FEATURE_VERSION,
        "feature_columns": list(FEATURE_COLUMNS),
        "output": "P(chasing team wins) = predict_proba(...)[:, 1]; model classes [0, 1]",
        "training": {
            "seasons": [2008, selection["split"]["train_until"]],
            "matches": train["n_matches"],
            "states": train["n_states"],
            "trained_on": date,
            "experiment": selection["experiment"],
            "config_id": sel["config_id"],
            "params": sel["params"],
            "weighting": sel["weighting"],
            "seed": selection["seed"],
        },
        "base_rate": selection["base_rate"],
        "split": selection["split"],
        "dataset": {"source": selection["data"]["source"]["dataset"],
                    "checksum": selection["data"]["source"]["archive_checksum"],
                    "states_manifest_sha256": selection["data"]["manifest_sha256"]},
        # required: exact versions load_bundle() enforces. training_environment: for information only (it is
        # where the model was trained, e.g. with xgboost installed); nothing there is needed at runtime.
        "libraries": {
            "required": {name: selection["libraries"][name] for name in REQUIRED_LIBRARIES},
            "training_environment": selection["libraries"],
        },
        "historical_m4_results": {
            "note": ("Recorded during M4 for this exact model file and copied unchanged; not recomputed. "
                     "Validation 2023 was used for model selection (development evidence). Test 2024-2025 "
                     "was evaluated once after selection (independent evidence). The 2026 hold-out was not used."),
            "validation_2023": {k: selection["validation"][algorithm][k] for k in keep if k in selection["validation"][algorithm]},
            "test_2024_2025": {k: test["metrics"][algorithm][k] for k in keep},
            "test_evaluated_model_sha256": test["selected"]["model"]["sha256"],
        },
        "source": {
            "selection_sha256": sha256_file(source / "selection.json"),
            "test_results_sha256": sha256_file(source / "test_results.json"),
            "packaged_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "packaged_from_commit": git_head(),
        },
    }


def package(source: Path = SOURCE_DIR, models_dir: Path = MODELS_DIR, expected_sha: str = EXPECTED_SHA256) -> Path:
    """Create models/<version>/ atomically; return its path. Refuses to overwrite an existing bundle."""
    src_model = source / "models" / "logistic_regression.joblib"
    if not src_model.is_file():
        raise SystemExit(f"{src_model} not found; stopping")
    if sha256_file(src_model) != expected_sha:
        raise SystemExit(f"{src_model} has checksum {sha256_file(src_model)}, expected {expected_sha}; stopping")
    metadata = build_metadata(source, expected_sha)
    target = models_dir / metadata["version"]
    if target.exists():
        raise SystemExit(f"{target} already exists; bundles are never overwritten")

    models_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".bundle-", dir=models_dir))
    try:
        shutil.copyfile(src_model, tmp / MODEL_FILE)
        if sha256_file(tmp / MODEL_FILE) != expected_sha:
            raise SystemExit("the copied model does not have the expected checksum; stopping")
        (tmp / METADATA_FILE).write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        load_bundle(tmp)     # every load-time check, before the bundle becomes visible
        os.chmod(tmp, 0o755)  # mkdtemp creates 0700; bundles must be readable by the serving user
        os.rename(tmp, target)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
    return target


def set_champion(models_dir: Path, version: str) -> None:
    """Point models/champion.json at `version` (atomic replace; the old pointer survives any failure)."""
    pointer = models_dir / CHAMPION_FILE
    previous = json.loads(pointer.read_text())["version"] if pointer.is_file() else None
    record = {"version": version, "previous": previous,
              "set_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
              "set_by": "ml/package_bundle.py --set-champion (no automated quality gate yet)"}
    load_bundle(models_dir / version)
    fd, tmp = tempfile.mkstemp(prefix=".champion-", suffix=".json", dir=models_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(record, indent=2) + "\n")
        os.chmod(tmp, 0o644)  # mkstemp creates 0600
        os.replace(tmp, pointer)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--set-champion", action="store_true", help="point models/champion.json at the new bundle")
    args = parser.parse_args(argv)
    target = package()
    print(f"created {target.relative_to(REPO_ROOT)} ({EXPECTED_SHA256})")
    if args.set_champion:
        set_champion(MODELS_DIR, target.name)
        print(f"{(MODELS_DIR / CHAMPION_FILE).relative_to(REPO_ROOT)} -> {target.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
