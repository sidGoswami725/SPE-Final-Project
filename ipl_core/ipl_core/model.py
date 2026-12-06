"""Load a versioned model bundle and predict chasing-team win probabilities.

A bundle is a directory `models/<version>/` with:
- `model.joblib`: a scikit-learn Pipeline (one-hot + estimator) taking the nine FEATURE_COLUMNS;
- `metadata.json`: version, algorithm, feature version and columns, model SHA-256, required library
  versions, training period and historical results (written by ml/package_bundle.py).

`load_bundle()` validates everything it can **before** unpickling the model file: metadata, bundle format,
feature version and columns, installed library versions, and the model checksum. Joblib/pickle files are
only safe to load from this repository; never load a bundle from an untrusted source.

numpy, pandas, scikit-learn and joblib are imported only when a bundle is loaded, so `import ipl_core`
(parsing, states, features) stays dependency-free. Install them with `pip install "./ipl_core[model]"`.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version as installed_version
from numbers import Integral, Real
from pathlib import Path
from typing import Any

from ipl_core.features import CATEGORICAL_FEATURES, FEATURE_COLUMNS, FEATURE_VERSION
from ipl_core.match import FULL_INNINGS_BALLS, WICKETS_PER_INNINGS

BUNDLE_FORMAT = 1
MODEL_FILE = "model.joblib"
METADATA_FILE = "metadata.json"
CHAMPION_FILE = "champion.json"
ALGORITHMS = ("logistic_regression", "xgboost")
REQUIRED_METADATA = ("bundle_format", "version", "algorithm", "model_sha256", "feature_version",
                     "feature_columns", "libraries")
INTEGER_FEATURES = ("runs_remaining", "balls_remaining", "wickets_remaining", "season")
RATE_FEATURES = ("current_run_rate", "required_run_rate")


class BundleError(Exception):
    """A model bundle cannot be used."""


class BundleNotFound(BundleError):
    """The bundle directory, its model file or its metadata file is missing."""


class BundleCorrupt(BundleError):
    """Unreadable or invalid metadata, a checksum mismatch, or a model that is not what it claims."""


class IncompatibleBundle(BundleError):
    """Bundle format, feature version/columns or library versions do not match this installation."""


@dataclass(frozen=True)
class Bundle:
    path: Path
    version: str
    algorithm: str
    metadata: dict = field(repr=False)
    pipeline: Any = field(repr=False, compare=False)

    @property
    def feature_columns(self) -> tuple[str, ...]:
        return FEATURE_COLUMNS

    def predict_proba(self, rows) -> list[float]:
        """P(chasing team wins) for each row, in input order.

        `rows`: one row or a list of rows. A row is a mapping with exactly the FEATURE_COLUMNS keys (e.g.
        `MatchState.features()`) or a `MatchState` itself. Terminal states and malformed rows raise
        ValueError: terminal states are decided (probability 1.0 or 0.0) and never go to the model.
        """
        import pandas as pd

        checked = [_check_row(_as_mapping(r), i) for i, r in enumerate(_as_list(rows))]
        frame = pd.DataFrame(checked, columns=list(FEATURE_COLUMNS))
        probs = self.pipeline.predict_proba(frame)[:, 1]
        out = [float(p) for p in probs]
        if not all(math.isfinite(p) and 0.0 <= p <= 1.0 for p in out):
            raise BundleCorrupt(f"bundle {self.version} produced probabilities outside [0, 1]")
        return out


def load_bundle(path: str | Path) -> Bundle:
    """Validate and load the bundle in directory `path`. Raises a BundleError subclass if it is unusable."""
    path = Path(path)
    metadata_path, model_path = path / METADATA_FILE, path / MODEL_FILE
    if not path.is_dir():
        raise BundleNotFound(f"bundle directory not found: {path}")
    for p in (metadata_path, model_path):
        if not p.is_file():
            raise BundleNotFound(f"bundle {path.name} has no {p.name}")

    metadata = _read_metadata(metadata_path)
    _check_metadata(metadata, path)
    _check_libraries(metadata)
    actual = "sha256:" + hashlib.sha256(model_path.read_bytes()).hexdigest()
    if actual != metadata["model_sha256"]:
        raise BundleCorrupt(f"bundle {path.name}: {MODEL_FILE} checksum {actual} does not match metadata "
                            f"{metadata['model_sha256']}; refusing to load it")

    import joblib   # only after every check above has passed

    try:
        pipeline = joblib.load(model_path)
    except Exception as exc:   # a checksum-valid file that still fails to unpickle
        raise BundleCorrupt(f"bundle {path.name}: {MODEL_FILE} could not be loaded: {exc}") from exc
    _check_pipeline(pipeline, path)
    return Bundle(path=path, version=metadata["version"], algorithm=metadata["algorithm"], metadata=metadata,
                  pipeline=pipeline)


def load_champion(models_dir: str | Path = "models") -> Bundle:
    """Load the bundle named by `<models_dir>/champion.json` (the model the application serves)."""
    models_dir = Path(models_dir)
    pointer = models_dir / CHAMPION_FILE
    if not pointer.is_file():
        raise BundleNotFound(f"no {CHAMPION_FILE} in {models_dir}")
    try:
        name = json.loads(pointer.read_text(encoding="utf-8"))["version"]
    except (ValueError, KeyError, TypeError) as exc:
        raise BundleCorrupt(f"{pointer} is not a valid champion pointer: {exc}") from exc
    if not isinstance(name, str) or not name or Path(name).name != name:
        raise BundleCorrupt(f"{pointer} names an invalid bundle version: {name!r}")
    bundle = load_bundle(models_dir / name)
    if bundle.version != name:
        raise BundleCorrupt(f"{pointer} names {name} but that bundle's metadata says {bundle.version}")
    return bundle


# --------------------------------------------------------------------------------------------------
# Validation helpers
# --------------------------------------------------------------------------------------------------

def _read_metadata(path: Path) -> dict:
    try:
        metadata = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise BundleCorrupt(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(metadata, dict):
        raise BundleCorrupt(f"{path} must contain a JSON object")
    missing = [k for k in REQUIRED_METADATA if k not in metadata]
    if missing:
        raise BundleCorrupt(f"{path} is missing {', '.join(missing)}")
    return metadata


def _check_metadata(m: dict, path: Path) -> None:
    if m["bundle_format"] != BUNDLE_FORMAT:
        raise IncompatibleBundle(f"bundle {path.name}: bundle_format {m['bundle_format']!r}, this ipl_core "
                                 f"reads format {BUNDLE_FORMAT}")
    if m["feature_version"] != FEATURE_VERSION:
        raise IncompatibleBundle(f"bundle {path.name}: feature_version {m['feature_version']!r}, this ipl_core "
                                 f"computes feature version {FEATURE_VERSION}")
    if m["feature_columns"] != list(FEATURE_COLUMNS):
        raise IncompatibleBundle(f"bundle {path.name}: feature_columns {m['feature_columns']} differ from "
                                 f"FEATURE_COLUMNS {list(FEATURE_COLUMNS)}")
    if m["algorithm"] not in ALGORITHMS:
        raise BundleCorrupt(f"bundle {path.name}: unknown algorithm {m['algorithm']!r}")
    if not isinstance(m["version"], str) or not m["version"]:
        raise BundleCorrupt(f"bundle {path.name}: invalid version {m['version']!r}")
    sha = m["model_sha256"]
    if not (isinstance(sha, str) and sha.startswith("sha256:") and len(sha) == 71):
        raise BundleCorrupt(f"bundle {path.name}: invalid model_sha256 {sha!r}")
    required = m["libraries"].get("required") if isinstance(m["libraries"], dict) else None
    if not isinstance(required, dict) or not required:
        raise BundleCorrupt(f"bundle {path.name}: libraries.required must list the libraries to load it")


def _check_libraries(m: dict) -> None:
    """Every required library installed at exactly the recorded version (checked without importing it)."""
    problems = []
    for name, wanted in m["libraries"]["required"].items():
        try:
            have = installed_version(name)
        except PackageNotFoundError:
            problems.append(f"{name} {wanted} is not installed")
            continue
        if have != wanted:
            problems.append(f"{name} {have} is installed, the bundle needs {wanted}")
    if problems:
        raise IncompatibleBundle(f"bundle {m['version']}: " + "; ".join(problems)
                                 + ' (install the pinned versions: pip install "./ipl_core[model]")')


def _check_pipeline(pipeline: Any, path: Path) -> None:
    names = getattr(pipeline, "feature_names_in_", None)
    if not hasattr(pipeline, "predict_proba") or names is None or list(names) != list(FEATURE_COLUMNS):
        raise BundleCorrupt(f"bundle {path.name}: model is not a fitted pipeline over FEATURE_COLUMNS")
    if [int(c) for c in getattr(pipeline, "classes_", [])] != [0, 1]:
        raise BundleCorrupt(f"bundle {path.name}: model classes must be [0, 1] (1 = chasing team wins)")


def _as_list(rows) -> list:
    if isinstance(rows, Mapping) or hasattr(rows, "features"):
        return [rows]
    if isinstance(rows, (str, bytes)) or not isinstance(rows, Iterable):
        raise ValueError("rows must be a feature mapping, a MatchState, or a list of them")
    rows = list(rows)
    if not rows:
        raise ValueError("no rows to predict")
    return rows


def _as_mapping(row) -> Mapping:
    if hasattr(row, "features") and callable(row.features):
        return row.features()   # MatchState: refuses terminal states itself
    if not isinstance(row, Mapping):
        raise ValueError(f"expected a feature mapping or MatchState, got {type(row).__name__}")
    return row


def _check_row(row: Mapping, i: int) -> dict:
    keys = list(row)
    if set(keys) != set(FEATURE_COLUMNS) or len(keys) != len(FEATURE_COLUMNS):
        missing = [c for c in FEATURE_COLUMNS if c not in row]
        extra = [k for k in keys if k not in FEATURE_COLUMNS]
        raise ValueError(f"row {i}: features must be exactly FEATURE_COLUMNS; missing {missing}, unexpected {extra}")
    for name in INTEGER_FEATURES:
        v = row[name]
        if isinstance(v, bool) or not isinstance(v, Integral):
            raise ValueError(f"row {i}: {name} must be an integer, got {v!r}")
    for name in RATE_FEATURES:
        v = row[name]
        if isinstance(v, bool) or not isinstance(v, Real) or not math.isfinite(v) or v < 0:
            raise ValueError(f"row {i}: {name} must be a finite number >= 0, got {v!r}")
    for name in CATEGORICAL_FEATURES:
        if not isinstance(row[name], str) or not row[name]:
            raise ValueError(f"row {i}: {name} must be a non-empty string, got {row[name]!r}")
    runs, balls, wickets = row["runs_remaining"], row["balls_remaining"], row["wickets_remaining"]
    if runs <= 0 or balls <= 0 or wickets <= 0:
        raise ValueError(f"row {i}: terminal state (runs_remaining={runs}, balls_remaining={balls}, "
                         f"wickets_remaining={wickets}); its outcome is decided and it is never passed to the model")
    if balls > FULL_INNINGS_BALLS or wickets > WICKETS_PER_INNINGS:
        raise ValueError(f"row {i}: balls_remaining must be <= {FULL_INNINGS_BALLS} and wickets_remaining <= "
                         f"{WICKETS_PER_INNINGS}, got {balls} and {wickets}")
    return {name: row[name] for name in FEATURE_COLUMNS}
